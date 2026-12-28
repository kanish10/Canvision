package monitor

import (
	"context"
	"encoding/json"
	"errors"
	"path/filepath"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/twmb/franz-go/pkg/kadm"
	"github.com/twmb/franz-go/pkg/kfake"
	"github.com/twmb/franz-go/pkg/kgo"
)

func fakeCluster(t *testing.T) *kfake.Cluster {
	t.Helper()
	cluster, err := kfake.NewCluster(kfake.NumBrokers(1), kfake.SeedTopics(3, "vehicle.can.frames", "fleet.alerts"))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(cluster.Close)
	return cluster
}

func fakeProducer(t *testing.T, cluster *kfake.Cluster) *kgo.Client {
	t.Helper()
	producer, err := kgo.NewClient(kgo.SeedBrokers(cluster.ListenAddrs()...), kgo.RequiredAcks(kgo.AllISRAcks()))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(producer.Close)
	return producer
}

func produceRecords(t *testing.T, producer *kgo.Client, records ...*kgo.Record) {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	if err := producer.ProduceSync(ctx, records...).FirstErr(); err != nil {
		t.Fatal(err)
	}
}

func startTestService(t *testing.T, cluster *kfake.Cluster, engine *Engine, group string) func() {
	t.Helper()
	service, err := NewService(Config{Brokers: cluster.ListenAddrs(), Group: group, Address: "127.0.0.1:0", StartAtBeginning: true}, engine)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan struct{})
	var runErr error
	go func() {
		runErr = service.Run(ctx)
		close(done)
	}()
	var once sync.Once
	stop := func() {
		once.Do(func() {
			cancel()
			select {
			case <-done:
			case <-time.After(15 * time.Second):
				t.Error("monitor did not stop after cancellation")
			}
			service.Close()
			select {
			case <-done:
				if runErr != nil && !errors.Is(runErr, context.Canceled) {
					t.Errorf("monitor exited with unexpected error: %v", runErr)
				}
			default:
			}
		})
	}
	t.Cleanup(stop)
	return stop
}

func await(t *testing.T, description string, condition func() bool) {
	t.Helper()
	deadline := time.Now().Add(15 * time.Second)
	for time.Now().Before(deadline) {
		if condition() {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatalf("timed out waiting for %s", description)
}

func TestKafkaPerVehicleOrdering(t *testing.T) {
	cluster := fakeCluster(t)
	producer := fakeProducer(t, cluster)
	const perVehicle = 64 // A test fixture size, not a throughput measurement.
	var records []*kgo.Record
	for sequence := uint64(1); sequence <= perVehicle; sequence++ {
		for _, id := range []string{"vehicle-a", "vehicle-b"} {
			records = append(records, frameRecord(t, id, sequence, int(sequence), time.Now()))
		}
	}
	produceRecords(t, producer, records...)
	partitions := make(map[string]int32)
	for _, record := range records {
		key := string(record.Key)
		if partition, exists := partitions[key]; exists && partition != record.Partition {
			t.Fatalf("vehicle %s moved from partition %d to %d", key, partition, record.Partition)
		}
		partitions[key] = record.Partition
	}
	engine, err := Open(filepath.Join(t.TempDir(), "state.db"), time.Now)
	if err != nil {
		t.Fatal(err)
	}
	engine.SetCaptureLatencies(true)
	t.Cleanup(func() { _ = engine.Close() })
	startTestService(t, cluster, engine, "ordering")
	await(t, "all interleaved vehicle frames", func() bool { return engine.Stats().Processed == 2*perVehicle })
	stats := engine.Stats()
	if stats.Duplicates != 0 || stats.SequenceGaps != 0 {
		t.Fatalf("per-vehicle order violated: %+v", stats)
	}
	for _, id := range []string{"vehicle-a", "vehicle-b"} {
		vehicle := findVehicle(t, engine, id)
		if vehicle.LastSequence != perVehicle || vehicle.Speed == nil || *vehicle.Speed != float64(perVehicle)/100 {
			t.Fatalf("last state for %s = %+v", id, vehicle)
		}
	}
}

func TestKafkaDuplicateDeliveryIsIdempotent(t *testing.T) {
	cluster := fakeCluster(t)
	producer := fakeProducer(t, cluster)
	// Same event at distinct Kafka offsets is an application-level duplicate.
	first := frameRecord(t, "vehicle-a", 1, 20001, time.Now())
	second := frameRecord(t, "vehicle-a", 1, 20001, time.Now())
	produceRecords(t, producer, first, second)
	engine, err := Open(filepath.Join(t.TempDir(), "state.db"), time.Now)
	if err != nil {
		t.Fatal(err)
	}
	engine.SetCaptureLatencies(true)
	t.Cleanup(func() { _ = engine.Close() })
	startTestService(t, cluster, engine, "duplicate-delivery")
	await(t, "unique event and duplicate", func() bool {
		stats := engine.Stats()
		return stats.Processed == 1 && stats.Duplicates == 1
	})
	if alerts := alertsOfKind(engine, "out_of_range"); len(alerts) != 1 {
		t.Fatalf("duplicate event emitted duplicate alerts: %+v", alerts)
	}
	if engine.Stats().LatencySamples != 1 {
		t.Fatal("duplicate was counted as a second processed latency observation")
	}
}

func TestKafkaAlertRules(t *testing.T) {
	// The clock and rates here are controlled test inputs. They are not benchmark
	// samples; Kafka is kfake's in-process protocol implementation.
	for _, kind := range []string{"silent", "rate_drop", "out_of_range"} {
		t.Run(kind, func(t *testing.T) {
			cluster := fakeCluster(t)
			producer := fakeProducer(t, cluster)
			base := time.Unix(1700000000, 0)
			var currentNS atomic.Int64
			currentNS.Store(base.Add(100 * time.Millisecond).UnixNano())
			clock := func() time.Time { return time.Unix(0, currentNS.Load()) }
			engine, err := Open(filepath.Join(t.TempDir(), "state.db"), clock)
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() { _ = engine.Close() })
			startTestService(t, cluster, engine, "alert-"+kind)
			count, rawSpeed := 1, 10000
			if kind == "rate_drop" {
				count = 10
			} else if kind == "out_of_range" {
				rawSpeed = 20001
			}
			var first []*kgo.Record
			for i := 1; i <= count; i++ {
				first = append(first, frameRecord(t, "vehicle-a", uint64(i), rawSpeed, clock()))
			}
			produceRecords(t, producer, first...)
			await(t, "initial fixture frames", func() bool { return engine.Stats().Processed == uint64(count) })
			switch kind {
			case "silent":
				currentNS.Store(clock().Add(2*time.Second + time.Nanosecond).UnixNano())
				mustTick(t, engine)
			case "rate_drop":
				currentNS.Store(base.Add(time.Second).UnixNano())
				mustTick(t, engine)
				currentNS.Store(base.Add(1100 * time.Millisecond).UnixNano())
				var reduced []*kgo.Record
				for i := 11; i <= 14; i++ {
					reduced = append(reduced, frameRecord(t, "vehicle-a", uint64(i), rawSpeed, clock()))
				}
				produceRecords(t, producer, reduced...)
				await(t, "reduced-rate fixture frames", func() bool { return engine.Stats().Processed == 14 })
				currentNS.Store(base.Add(2 * time.Second).UnixNano())
				mustTick(t, engine)
			}
			await(t, "alert rule "+kind, func() bool { return len(alertsOfKind(engine, kind)) == 1 })
			consumer, err := kgo.NewClient(kgo.SeedBrokers(cluster.ListenAddrs()...),
				kgo.ConsumeTopics("fleet.alerts"), kgo.ConsumeResetOffset(kgo.NewOffset().AtStart()))
			if err != nil {
				t.Fatal(err)
			}
			defer consumer.Close()
			ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
			defer cancel()
			for ctx.Err() == nil {
				fetches := consumer.PollFetches(ctx)
				if errs := fetches.Errors(); len(errs) > 0 && ctx.Err() == nil {
					t.Fatalf("alert fetch: %+v", errs)
				}
				for _, received := range fetches.Records() {
					var emitted Alert
					if err := json.Unmarshal(received.Value, &emitted); err != nil {
						t.Fatal(err)
					}
					if emitted.Kind == kind && emitted.VehicleID == "vehicle-a" {
						return
					}
				}
			}
			t.Fatalf("%s alert did not reach fleet.alerts", kind)
		})
	}
}

func TestKafkaConsumerRestartWithoutEventLoss(t *testing.T) {
	for _, crashPoint := range []string{"after_commit", "after_state_before_commit"} {
		t.Run(crashPoint, func(t *testing.T) {
			cluster := fakeCluster(t)
			producer := fakeProducer(t, cluster)
			path := filepath.Join(t.TempDir(), "state.db")
			engine, err := Open(path, time.Now)
			if err != nil {
				t.Fatal(err)
			}
			first := frameRecord(t, "vehicle-a", 1, 100, time.Now())
			produceRecords(t, producer, first)
			if crashPoint == "after_commit" {
				stop := startTestService(t, cluster, engine, "restart")
				await(t, "first event before restart", func() bool { return engine.Stats().Processed == 1 })
				admin := kadm.NewClient(producer)
				await(t, "committed offset before restart", func() bool {
					ctx, cancel := context.WithTimeout(context.Background(), time.Second)
					defer cancel()
					offsets, err := admin.FetchOffsets(ctx, "restart")
					if err != nil {
						return false
					}
					offset, ok := offsets.Lookup(first.Topic, first.Partition)
					return ok && offset.Err == nil && offset.At == first.Offset+1
				})
				stop()
			} else {
				// Simulate a process crash after the durable state transaction, before
				// its Kafka offset commit: the fresh group must replay this record.
				mustProcess(t, engine, first)
			}
			if err := engine.Close(); err != nil {
				t.Fatal(err)
			}
			produceRecords(t, producer,
				frameRecord(t, "vehicle-a", 2, 200, time.Now()),
				frameRecord(t, "vehicle-a", 3, 300, time.Now()))
			engine, err = Open(path, time.Now)
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() { _ = engine.Close() })
			startTestService(t, cluster, engine, "restart")
			await(t, "remaining events after restart", func() bool {
				for _, vehicle := range engine.Vehicles() {
					if vehicle.VehicleID == "vehicle-a" && vehicle.LastSequence == 3 {
						return true
					}
				}
				return false
			})
			vehicle := findVehicle(t, engine, "vehicle-a")
			if vehicle.Speed == nil || *vehicle.Speed != 3 {
				t.Fatalf("restart lost final event: %+v", vehicle)
			}
			if engine.Stats().SequenceGaps != 0 {
				t.Fatalf("restart skipped event sequence: %+v", engine.Stats())
			}
			if engine.Stats().Processed != 3 {
				t.Fatalf("restart lost unique event accounting: %+v", engine.Stats())
			}
			if crashPoint == "after_state_before_commit" && engine.Stats().Duplicates != 1 {
				t.Fatalf("uncommitted record was not idempotently replayed: %+v", engine.Stats())
			}
		})
	}
}

func TestKafkaDurableAlertOutboxSurvivesRestart(t *testing.T) {
	cluster := fakeCluster(t)
	producer := fakeProducer(t, cluster)
	path := filepath.Join(t.TempDir(), "state.db")
	engine, err := Open(path, time.Now)
	if err != nil {
		t.Fatal(err)
	}
	record := frameRecord(t, "vehicle-a", 1, 20001, time.Now())
	produceRecords(t, producer, record)
	mustProcess(t, engine, record)
	alert := alertsOfKind(engine, "out_of_range")[0]
	if err := engine.Close(); err != nil {
		t.Fatal(err)
	}
	engine, err = Open(path, time.Now)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = engine.Close() })
	startTestService(t, cluster, engine, "outbox-restart")
	consumer, err := kgo.NewClient(kgo.SeedBrokers(cluster.ListenAddrs()...),
		kgo.ConsumeTopics("fleet.alerts"), kgo.ConsumeResetOffset(kgo.NewOffset().AtStart()))
	if err != nil {
		t.Fatal(err)
	}
	defer consumer.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	for ctx.Err() == nil {
		fetches := consumer.PollFetches(ctx)
		if errs := fetches.Errors(); len(errs) > 0 && ctx.Err() == nil {
			t.Fatalf("alert fetch: %+v", errs)
		}
		for _, received := range fetches.Records() {
			var emitted Alert
			if err := json.Unmarshal(received.Value, &emitted); err != nil {
				t.Fatal(err)
			}
			if emitted.ID == alert.ID && emitted.Kind == "out_of_range" && emitted.VehicleID == "vehicle-a" {
				if string(received.Key) != "vehicle-a" {
					t.Fatalf("alert Kafka key = %q, want vehicle-a", received.Key)
				}
				await(t, "acknowledged outbox deletion", func() bool {
					pending, err := engine.PendingAlerts()
					if err != nil {
						t.Fatal(err)
					}
					for _, queued := range pending {
						if queued.ID == alert.ID {
							return false
						}
					}
					return true
				})
				return
			}
		}
	}
	t.Fatal("durable alert was not published after restarting the monitor")
}
