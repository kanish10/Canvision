package monitor

import (
	"encoding/json"
	"path/filepath"
	"testing"
	"time"

	"github.com/twmb/franz-go/pkg/kgo"
)

func frameRecord(t *testing.T, vehicle string, sequence uint64, rawSpeed int, now time.Time) *kgo.Record {
	t.Helper()
	frame := Frame{
		VehicleID: vehicle, SessionID: "test-session", Sequence: sequence,
		CanID: 0xb6, DLC: 8, Data: []int{rawSpeed >> 8, rawSpeed & 255, 0, 0, 0, 0, 0, 0},
		ProduceTimestampNS: now.Add(-time.Millisecond).UnixNano(),
	}
	value, err := json.Marshal(frame)
	if err != nil {
		t.Fatal(err)
	}
	return &kgo.Record{Topic: "vehicle.can.frames", Key: []byte(vehicle), Value: value}
}

func mustProcess(t *testing.T, engine *Engine, records ...*kgo.Record) {
	t.Helper()
	if err := engine.Process(records); err != nil {
		t.Fatal(err)
	}
}

func mustTick(t *testing.T, engine *Engine) {
	t.Helper()
	if err := engine.Tick(); err != nil {
		t.Fatal(err)
	}
}

func alertsOfKind(engine *Engine, kind string) []Alert {
	var alerts []Alert
	for _, alert := range engine.Alerts() {
		if alert.Kind == kind {
			alerts = append(alerts, alert)
		}
	}
	return alerts
}

func findVehicle(t *testing.T, engine *Engine, id string) Vehicle {
	t.Helper()
	for _, vehicle := range engine.Vehicles() {
		if vehicle.VehicleID == id {
			return vehicle
		}
	}
	t.Fatalf("vehicle %q missing from state", id)
	return Vehicle{}
}

func TestAlertRules(t *testing.T) {
	// These are deliberately controlled fixtures, not performance measurements.
	tests := []struct {
		name string
		run  func(*testing.T, *Engine, *time.Time)
	}{
		{
			name: "silence is strictly over two seconds and resets after recovery",
			run: func(t *testing.T, engine *Engine, now *time.Time) {
				mustProcess(t, engine, frameRecord(t, "vehicle-a", 1, 10000, *now))
				*now = now.Add(2 * time.Second)
				mustTick(t, engine)
				if got := len(alertsOfKind(engine, "silent")); got != 0 {
					t.Fatalf("exactly two seconds: got %d silence alerts", got)
				}
				*now = now.Add(time.Nanosecond)
				mustTick(t, engine)
				mustTick(t, engine)
				if got := len(alertsOfKind(engine, "silent")); got != 1 {
					t.Fatalf("continuous silence: got %d alerts, want one", got)
				}
				mustProcess(t, engine, frameRecord(t, "vehicle-a", 2, 10000, *now))
				*now = now.Add(2*time.Second + time.Nanosecond)
				mustTick(t, engine)
				if got := len(alertsOfKind(engine, "silent")); got != 2 {
					t.Fatalf("second silence episode: got %d alerts, want two", got)
				}
			},
		},
		{
			name: "rate drop exceeds fifty percent and is isolated per vehicle",
			run: func(t *testing.T, engine *Engine, now *time.Time) {
				base := *now
				sequences := map[string]uint64{"vehicle-a": 0, "vehicle-b": 0}
				add := func(id string, count int) {
					for i := 0; i < count; i++ {
						sequences[id]++
						mustProcess(t, engine, frameRecord(t, id, sequences[id], 10000, *now))
					}
				}
				*now = base.Add(100 * time.Millisecond)
				add("vehicle-a", 10)
				add("vehicle-b", 10)
				*now = base.Add(time.Second)
				mustTick(t, engine)
				if got := findVehicle(t, engine, "vehicle-a").BaselineFramesPerSecond; got != 10 {
					t.Fatalf("baseline = %v, want fixture rate 10", got)
				}
				*now = base.Add(1100 * time.Millisecond)
				add("vehicle-a", 5) // Exactly fifty percent is not an alert.
				add("vehicle-b", 10)
				*now = base.Add(2 * time.Second)
				mustTick(t, engine)
				if got := len(alertsOfKind(engine, "rate_drop")); got != 0 {
					t.Fatalf("exactly fifty percent drop generated %d alerts", got)
				}
				*now = base.Add(2100 * time.Millisecond)
				add("vehicle-a", 4)
				add("vehicle-b", 10)
				*now = base.Add(3 * time.Second)
				mustTick(t, engine)
				alerts := alertsOfKind(engine, "rate_drop")
				if len(alerts) != 1 || alerts[0].VehicleID != "vehicle-a" {
					t.Fatalf("rate alerts = %+v, want one for vehicle-a", alerts)
				}
				*now = base.Add(3100 * time.Millisecond)
				add("vehicle-a", 10)
				add("vehicle-b", 10)
				*now = base.Add(4 * time.Second)
				mustTick(t, engine)
				*now = base.Add(4100 * time.Millisecond)
				add("vehicle-a", 4)
				add("vehicle-b", 10)
				*now = base.Add(5 * time.Second)
				mustTick(t, engine)
				if got := len(alertsOfKind(engine, "rate_drop")); got != 2 {
					t.Fatalf("drop after recovery: got %d alerts, want two", got)
				}
			},
		},
		{
			name: "mock speed boundary and repeated out of range frames",
			run: func(t *testing.T, engine *Engine, now *time.Time) {
				steps := []struct {
					rawSpeed int
					alerts   int
				}{{0, 0}, {20000, 0}, {20001, 1}, {20002, 1}, {19999, 1}, {20001, 2}}
				for i, step := range steps {
					*now = now.Add(time.Millisecond)
					mustProcess(t, engine, frameRecord(t, "vehicle-a", uint64(i+1), step.rawSpeed, *now))
					if got := len(alertsOfKind(engine, "out_of_range")); got != step.alerts {
						t.Fatalf("raw speed %d: got %d alerts, want %d", step.rawSpeed, got, step.alerts)
					}
					vehicle := findVehicle(t, engine, "vehicle-a")
					if vehicle.Speed == nil || *vehicle.Speed != float64(step.rawSpeed)/100 {
						t.Fatalf("decoded speed = %v, raw fixture = %d", vehicle.Speed, step.rawSpeed)
					}
				}
			},
		},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			now := time.Unix(1700000000, 0)
			engine, err := Open(filepath.Join(t.TempDir(), "state.db"), func() time.Time { return now })
			if err != nil {
				t.Fatal(err)
			}
			t.Cleanup(func() { _ = engine.Close() })
			test.run(t, engine, &now)
		})
	}
}

func TestDuplicateDeliveryDoesNotMutateState(t *testing.T) {
	now := time.Unix(1700000000, 0)
	path := filepath.Join(t.TempDir(), "state.db")
	engine, err := Open(path, func() time.Time { return now })
	if err != nil {
		t.Fatal(err)
	}
	engine.SetCaptureLatencies(true)
	record := frameRecord(t, "vehicle-a", 1, 20001, now)
	mustProcess(t, engine, record)
	first := findVehicle(t, engine, "vehicle-a")
	firstAlert := alertsOfKind(engine, "out_of_range")[0]
	now = now.Add(time.Second)
	mustProcess(t, engine, record)
	if got := findVehicle(t, engine, "vehicle-a"); got.LastSeenTimestampNS != first.LastSeenTimestampNS {
		t.Fatalf("duplicate changed last-seen timestamp: %d -> %d", first.LastSeenTimestampNS, got.LastSeenTimestampNS)
	}
	if stats := engine.Stats(); stats.Processed != 1 || stats.Duplicates != 1 || stats.LatencySamples != 1 {
		t.Fatalf("duplicate accounting = %+v", stats)
	}
	if len(engine.Latencies()) != 1 || len(alertsOfKind(engine, "out_of_range")) != 1 {
		t.Fatal("duplicate changed processing samples or emitted another alert")
	}
	if err := engine.Close(); err != nil {
		t.Fatal(err)
	}
	engine, err = Open(path, func() time.Time { return now })
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = engine.Close() })
	mustProcess(t, engine, record)
	if got := findVehicle(t, engine, "vehicle-a"); got.LastSequence != 1 || got.LastSeenTimestampNS != first.LastSeenTimestampNS {
		t.Fatalf("replayed event after restart changed durable state: %+v", got)
	}
	alerts := alertsOfKind(engine, "out_of_range")
	if len(alerts) != 1 || alerts[0].ID != firstAlert.ID {
		t.Fatalf("restart did not preserve idempotent alert identity: %+v", alerts)
	}
}
