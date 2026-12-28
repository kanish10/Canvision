// Package monitor provides the durable fleet state machine and Kafka service.
package monitor

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"sort"
	"sync"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/twmb/franz-go/pkg/kgo"
	bolt "go.etcd.io/bbolt"
)

const FramesTopic = "vehicle.can.frames"
const AlertsTopic = "fleet.alerts"

type Frame struct {
	VehicleID          string `json:"vehicle_id"`
	SessionID          string `json:"session_id"`
	Sequence           uint64 `json:"sequence"`
	CanID              uint32 `json:"can_id"`
	CanFlags           uint32 `json:"can_flags,omitempty"`
	DLC                int    `json:"dlc"`
	Data               []int  `json:"data"`
	ProduceTimestampNS int64  `json:"produce_timestamp_ns"`
}

type Vehicle struct {
	VehicleID               string   `json:"vehicle_id"`
	SessionID               string   `json:"session_id"`
	LastSequence            uint64   `json:"last_sequence"`
	LastSeenTimestampNS     int64    `json:"last_seen_timestamp_ns"`
	FramesPerSecond         float64  `json:"frames_per_second"`
	BaselineFramesPerSecond float64  `json:"baseline_frames_per_second"`
	Speed                   *float64 `json:"speed"`
	Status                  string   `json:"status"`
}
type vehicleState struct {
	Vehicle
	WindowStartNS int64             `json:"window_start_ns"`
	WindowCount   uint64            `json:"window_count"`
	Active        map[string]bool   `json:"active"`
	Generation    map[string]uint64 `json:"generation"`
}
type Alert struct {
	ID                  string `json:"id"`
	VehicleID           string `json:"vehicle_id"`
	Kind                string `json:"kind"`
	Message             string `json:"message"`
	CreatedTimestampNS  int64  `json:"created_timestamp_ns"`
	TriggerTimestampNS  int64  `json:"trigger_timestamp_ns"`
	LastSeenTimestampNS int64  `json:"last_seen_timestamp_ns"`
}
type Stream struct {
	VehicleID    string `json:"vehicle_id"`
	SessionID    string `json:"session_id"`
	LastSequence uint64 `json:"last_sequence"`
	Processed    uint64 `json:"processed"`
}
type Stats struct {
	Received       uint64   `json:"received"`
	Processed      uint64   `json:"processed"`
	Duplicates     uint64   `json:"duplicates"`
	Rejected       uint64   `json:"rejected"`
	SequenceGaps   uint64   `json:"sequence_gaps"`
	ConsumerLag    int64    `json:"consumer_lag"`
	MaxConsumerLag int64    `json:"max_consumer_lag"`
	LagSamples     uint64   `json:"lag_samples"`
	LatencySamples uint64   `json:"latency_samples"`
	Streams        []Stream `json:"streams"`
}

type Engine struct {
	mu               sync.Mutex
	db               *bolt.DB
	clock            func() time.Time
	latencies        []int64
	lag, maxLag      int64
	lagSamples       uint64
	captureLatencies bool
	eventLatency     prometheus.Histogram
	alertLatency     prometheus.Histogram
}

var bucketNames = []string{"vehicles", "streams", "alerts", "pending", "meta"}

func Open(path string, clock func() time.Time) (*Engine, error) {
	if clock == nil {
		clock = time.Now
	}
	db, err := bolt.Open(path, 0600, &bolt.Options{Timeout: time.Second})
	if err != nil {
		return nil, err
	}
	e := &Engine{db: db, clock: clock, latencies: make([]int64, 0),
		eventLatency: prometheus.NewHistogram(prometheus.HistogramOpts{Name: "fleet_event_latency_seconds", Help: "Produce timestamp to durable consumer batch commit, seconds", Buckets: prometheus.ExponentialBuckets(0.0001, 2, 20)}),
		alertLatency: prometheus.NewHistogram(prometheus.HistogramOpts{Name: "fleet_alert_latency_seconds", Help: "Rule trigger to durable alert creation, seconds", Buckets: prometheus.ExponentialBuckets(0.0001, 2, 20)}),
	}
	err = db.Update(func(tx *bolt.Tx) error {
		for _, name := range bucketNames {
			if _, err := tx.CreateBucketIfNotExists([]byte(name)); err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		db.Close()
		return nil, err
	}
	return e, nil
}
func (e *Engine) Close() error { e.mu.Lock(); defer e.mu.Unlock(); return e.db.Close() }
func putJSON(b *bolt.Bucket, key string, v any) error {
	raw, err := json.Marshal(v)
	if err != nil {
		return err
	}
	return b.Put([]byte(key), raw)
}
func loadJSON(b *bolt.Bucket, key string, v any) error {
	raw := b.Get([]byte(key))
	if raw == nil {
		return nil
	}
	return json.Unmarshal(raw, v)
}
func streamKey(session, vehicle string) string {
	raw, _ := json.Marshal([]string{session, vehicle})
	return string(raw)
}
func validFrame(f Frame, key []byte) bool {
	if f.VehicleID == "" || f.SessionID == "" || string(key) != f.VehicleID || f.Sequence == 0 || f.DLC < 0 || f.DLC > 8 || len(f.Data) != f.DLC || f.ProduceTimestampNS <= 0 || f.CanID > 0x1fffffff {
		return false
	}
	for _, b := range f.Data {
		if b < 0 || b > 255 {
			return false
		}
	}
	return true
}
func status(v vehicleState) string {
	if v.Active["silent"] {
		return "silent"
	}
	if v.Active["rate_drop"] || v.Active["out_of_range"] {
		return "warning"
	}
	return "healthy"
}
func newAlert(tx *bolt.Tx, v *vehicleState, kind, message string, trigger, now int64, created *[]Alert) error {
	if v.Active[kind] {
		return nil
	}
	v.Active[kind] = true
	v.Generation[kind]++
	identity, _ := json.Marshal([]any{v.VehicleID, kind, v.Generation[kind], v.LastSeenTimestampNS})
	digest := sha256.Sum256(identity)
	a := Alert{ID: hex.EncodeToString(digest[:]), VehicleID: v.VehicleID, Kind: kind, Message: message, CreatedTimestampNS: now, TriggerTimestampNS: trigger, LastSeenTimestampNS: v.LastSeenTimestampNS}
	if err := putJSON(tx.Bucket([]byte("alerts")), a.ID, a); err != nil {
		return err
	}
	if err := putJSON(tx.Bucket([]byte("pending")), a.ID, a); err != nil {
		return err
	}
	*created = append(*created, a)
	return nil
}
func advanceWindows(tx *bolt.Tx, v *vehicleState, now int64, created *[]Alert) error {
	const second = int64(time.Second)
	// Only the last nonempty window and a possible intervening zero window matter.
	if now < v.WindowStartNS+second {
		return nil
	}
	boundary := v.WindowStartNS + second
	rate := float64(v.WindowCount)
	if rate > v.BaselineFramesPerSecond {
		v.BaselineFramesPerSecond = rate
	}
	if now >= boundary+second {
		rate = 0
		boundary = now - now%second
	}
	v.FramesPerSecond = rate
	if v.BaselineFramesPerSecond > 0 && rate*2 < v.BaselineFramesPerSecond {
		if err := newAlert(tx, v, "rate_drop", fmt.Sprintf("frame rate %.0f/s fell by more than half of baseline %.0f/s", rate, v.BaselineFramesPerSecond), boundary, now, created); err != nil {
			return err
		}
	} else {
		v.Active["rate_drop"] = false
	}
	v.WindowStartNS = now - now%second
	v.WindowCount = 0
	return nil
}

// Process durably applies a Kafka batch. The caller must commit Kafka offsets only
// after this succeeds. A crash between these steps causes harmless redelivery.
func (e *Engine) Process(records []*kgo.Record) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	produced := make([]int64, 0, len(records))
	created := make([]Alert, 0)
	err := e.db.Update(func(tx *bolt.Tx) error {
		var stats Stats
		if err := loadJSON(tx.Bucket([]byte("meta")), "stats", &stats); err != nil {
			return err
		}
		for _, r := range records {
			stats.Received++
			var f Frame
			if r.Topic != FramesTopic || json.Unmarshal(r.Value, &f) != nil || !validFrame(f, r.Key) {
				stats.Rejected++
				continue
			}
			key := streamKey(f.SessionID, f.VehicleID)
			stream := Stream{SessionID: f.SessionID, VehicleID: f.VehicleID}
			if err := loadJSON(tx.Bucket([]byte("streams")), key, &stream); err != nil {
				return err
			}
			if f.Sequence <= stream.LastSequence {
				stats.Duplicates++
				continue
			}
			if f.Sequence > stream.LastSequence+1 {
				stats.SequenceGaps += f.Sequence - stream.LastSequence - 1
			}
			now := e.clock().UnixNano()
			var v vehicleState
			if err := loadJSON(tx.Bucket([]byte("vehicles")), f.VehicleID, &v); err != nil {
				return err
			}
			if v.VehicleID == "" {
				v = vehicleState{Vehicle: Vehicle{VehicleID: f.VehicleID}, WindowStartNS: now - now%int64(time.Second), Active: map[string]bool{}, Generation: map[string]uint64{}}
			}
			if err := advanceWindows(tx, &v, now, &created); err != nil {
				return err
			}
			v.SessionID = f.SessionID
			v.LastSequence = f.Sequence
			v.LastSeenTimestampNS = now
			v.WindowCount++
			v.Active["silent"] = false
			if f.CanFlags == 0 && f.CanID == 0xb6 && f.DLC >= 2 {
				speed := float64(f.Data[0]*256+f.Data[1]) / 100
				v.Speed = &speed
				if speed > 200 {
					if err := newAlert(tx, &v, "out_of_range", fmt.Sprintf("mock speed %.2f exceeds allowed 0..200", speed), f.ProduceTimestampNS, now, &created); err != nil {
						return err
					}
				} else {
					v.Active["out_of_range"] = false
				}
			}
			v.Status = status(v)
			if err := putJSON(tx.Bucket([]byte("vehicles")), f.VehicleID, v); err != nil {
				return err
			}
			stream.LastSequence = f.Sequence
			stream.Processed++
			if err := putJSON(tx.Bucket([]byte("streams")), key, stream); err != nil {
				return err
			}
			stats.Processed++
			produced = append(produced, f.ProduceTimestampNS)
		}
		return putJSON(tx.Bucket([]byte("meta")), "stats", stats)
	})
	if err != nil {
		return err
	}
	// This is measured after fsync/transaction commit, not before database work.
	now := e.clock().UnixNano()
	for _, t := range produced {
		latency := now - t
		if e.captureLatencies {
			e.latencies = append(e.latencies, latency)
		}
		e.eventLatency.Observe(float64(latency) / 1e9)
	}
	for _, a := range created {
		e.alertLatency.Observe(float64(now-a.TriggerTimestampNS) / 1e9)
	}
	return nil
}
func (e *Engine) Tick() error {
	e.mu.Lock()
	defer e.mu.Unlock()
	created := make([]Alert, 0)
	now := e.clock().UnixNano()
	err := e.db.Update(func(tx *bolt.Tx) error {
		b := tx.Bucket([]byte("vehicles"))
		updates := make([]vehicleState, 0)
		err := b.ForEach(func(_, raw []byte) error {
			var v vehicleState
			if err := json.Unmarshal(raw, &v); err != nil {
				return err
			}
			if err := advanceWindows(tx, &v, now, &created); err != nil {
				return err
			}
			if now-v.LastSeenTimestampNS > int64(2*time.Second) {
				if err := newAlert(tx, &v, "silent", "vehicle silent for over 2 seconds", v.LastSeenTimestampNS+int64(2*time.Second), now, &created); err != nil {
					return err
				}
			}
			v.Status = status(v)
			updates = append(updates, v)
			return nil
		})
		if err != nil {
			return err
		}
		for _, v := range updates {
			if err := putJSON(b, v.VehicleID, v); err != nil {
				return err
			}
		}
		return nil
	})
	if err == nil {
		committed := e.clock().UnixNano()
		for _, a := range created {
			e.alertLatency.Observe(float64(committed-a.TriggerTimestampNS) / 1e9)
		}
	}
	return err
}
func (e *Engine) Vehicles() []Vehicle {
	e.mu.Lock()
	defer e.mu.Unlock()
	out := make([]Vehicle, 0)
	_ = e.db.View(func(tx *bolt.Tx) error {
		return tx.Bucket([]byte("vehicles")).ForEach(func(_, raw []byte) error {
			var v vehicleState
			if err := json.Unmarshal(raw, &v); err != nil {
				return err
			}
			v.Status = status(v)
			out = append(out, v.Vehicle)
			return nil
		})
	})
	sort.Slice(out, func(i, j int) bool { return out[i].VehicleID < out[j].VehicleID })
	return out
}
func (e *Engine) Alerts() []Alert {
	e.mu.Lock()
	defer e.mu.Unlock()
	out := make([]Alert, 0)
	_ = e.db.View(func(tx *bolt.Tx) error {
		return tx.Bucket([]byte("alerts")).ForEach(func(_, raw []byte) error {
			var a Alert
			if err := json.Unmarshal(raw, &a); err != nil {
				return err
			}
			out = append(out, a)
			return nil
		})
	})
	sort.Slice(out, func(i, j int) bool {
		if out[i].CreatedTimestampNS == out[j].CreatedTimestampNS {
			return out[i].ID < out[j].ID
		}
		return out[i].CreatedTimestampNS > out[j].CreatedTimestampNS
	})
	return out
}
func (e *Engine) Stats() Stats {
	e.mu.Lock()
	defer e.mu.Unlock()
	var s Stats
	s.Streams = make([]Stream, 0)
	_ = e.db.View(func(tx *bolt.Tx) error {
		if err := loadJSON(tx.Bucket([]byte("meta")), "stats", &s); err != nil {
			return err
		}
		return tx.Bucket([]byte("streams")).ForEach(func(_, raw []byte) error {
			var stream Stream
			if err := json.Unmarshal(raw, &stream); err != nil {
				return err
			}
			s.Streams = append(s.Streams, stream)
			return nil
		})
	})
	if s.Streams == nil {
		s.Streams = make([]Stream, 0)
	}
	s.ConsumerLag = e.lag
	s.MaxConsumerLag = e.maxLag
	s.LagSamples = e.lagSamples
	s.LatencySamples = uint64(len(e.latencies))
	return s
}
func (e *Engine) SetCaptureLatencies(enabled bool) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.captureLatencies = enabled
}
func (e *Engine) Latencies() []int64 {
	e.mu.Lock()
	defer e.mu.Unlock()
	return append([]int64{}, e.latencies...)
}
func (e *Engine) SetLag(lag int64) {
	e.mu.Lock()
	defer e.mu.Unlock()
	e.lag = lag
	if lag > e.maxLag {
		e.maxLag = lag
	}
	e.lagSamples++
}
func (e *Engine) PendingAlerts() ([]Alert, error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	out := make([]Alert, 0)
	err := e.db.View(func(tx *bolt.Tx) error {
		return tx.Bucket([]byte("pending")).ForEach(func(_, raw []byte) error {
			var a Alert
			if err := json.Unmarshal(raw, &a); err != nil {
				return err
			}
			out = append(out, a)
			return nil
		})
	})
	return out, err
}
func (e *Engine) MarkAlertSent(id string) error {
	e.mu.Lock()
	defer e.mu.Unlock()
	return e.db.Update(func(tx *bolt.Tx) error { return tx.Bucket([]byte("pending")).Delete([]byte(id)) })
}
func (e *Engine) Validate() error {
	s := e.Stats()
	if s.Processed+s.Duplicates+s.Rejected != s.Received {
		return errors.New("durable accounting mismatch")
	}
	return nil
}
