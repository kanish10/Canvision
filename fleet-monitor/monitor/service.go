package monitor

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net"
	"net/http"
	"sync"
	"sync/atomic"
	"time"

	"github.com/gorilla/websocket"
	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"
	"github.com/twmb/franz-go/pkg/kadm"
	"github.com/twmb/franz-go/pkg/kgo"
)

type Config struct {
	Brokers          []string
	Group            string
	Address          string
	StartAtBeginning bool // explicit compatibility setting; earliest is the default
	StartAtEnd       bool
}
type Service struct {
	config         Config
	engine         *Engine
	client         *kgo.Client
	producer       *kgo.Client
	admin          *kadm.Client
	server         *http.Server
	positionsReady atomic.Bool
	ready          atomic.Bool
	closeOnce      sync.Once
	initialMu      sync.Mutex
	initialOffsets map[string]map[int32]int64
	closed         chan struct{}
}

func NewService(cfg Config, e *Engine) (*Service, error) {
	if e == nil || len(cfg.Brokers) == 0 || cfg.Group == "" {
		return nil, errors.New("engine, brokers, and consumer group required")
	}
	s := &Service{config: cfg, engine: e, initialOffsets: make(map[string]map[int32]int64), closed: make(chan struct{})}
	startAtBeginning := !cfg.StartAtEnd || cfg.StartAtBeginning
	producer, err := kgo.NewClient(kgo.SeedBrokers(cfg.Brokers...), kgo.RequiredAcks(kgo.AllISRAcks()), kgo.RecordDeliveryTimeout(10*time.Second))
	if err != nil {
		return nil, err
	}
	s.producer = producer
	s.admin = kadm.NewClient(producer)
	reset := kgo.NewOffset().AtEnd()
	if startAtBeginning {
		reset = kgo.NewOffset().AtStart()
	}
	client, err := kgo.NewClient(kgo.SeedBrokers(cfg.Brokers...), kgo.ConsumerGroup(cfg.Group), kgo.ConsumeTopics(FramesTopic),
		kgo.ConsumeResetOffset(reset), kgo.DisableAutoCommit(), kgo.BlockRebalanceOnPoll(), kgo.FetchMaxWait(100*time.Millisecond),
		kgo.AdjustFetchOffsetsFn(func(ctx context.Context, offsets map[string]map[int32]kgo.Offset) (map[string]map[int32]kgo.Offset, error) {
			// Resolve reset positions to concrete offsets BEFORE advertising readiness.
			// Otherwise a new producer can race the client's first atEnd resolution.
			var unresolved bool
			for _, parts := range offsets {
				for _, o := range parts {
					if o.EpochOffset().Offset < 0 {
						unresolved = true
					}
				}
			}
			if unresolved {
				var listed kadm.ListedOffsets
				var err error
				if startAtBeginning {
					listed, err = s.admin.ListStartOffsets(ctx, FramesTopic)
				} else {
					listed, err = s.admin.ListEndOffsets(ctx, FramesTopic)
				}
				if err != nil {
					return nil, err
				}
				for topic, parts := range offsets {
					for partition, o := range parts {
						if o.EpochOffset().Offset >= 0 {
							continue
						}
						resolved, ok := listed[topic][partition]
						if !ok || resolved.Err != nil || resolved.Offset < 0 {
							return nil, fmt.Errorf("resolve initial offset %s/%d: %v", topic, partition, resolved.Err)
						}
						parts[partition] = kgo.NewOffset().At(resolved.Offset).WithEpoch(-1)
					}
				}
			}
			s.initialMu.Lock()
			for topic, parts := range offsets {
				if s.initialOffsets[topic] == nil {
					s.initialOffsets[topic] = make(map[int32]int64)
				}
				for partition, o := range parts {
					s.initialOffsets[topic][partition] = o.EpochOffset().Offset
				}
			}
			s.initialMu.Unlock()
			s.positionsReady.Store(true)
			return offsets, nil
		}),
		kgo.OnPartitionsAssigned(func(context.Context, *kgo.Client, map[string][]int32) {
			s.ready.Store(false)
			s.positionsReady.Store(false)
		}),
		kgo.OnPartitionsRevoked(func(context.Context, *kgo.Client, map[string][]int32) {
			s.ready.Store(false)
			s.positionsReady.Store(false)
		}),
		kgo.OnPartitionsLost(func(context.Context, *kgo.Client, map[string][]int32) {
			s.ready.Store(false)
			s.positionsReady.Store(false)
		}),
	)
	if err != nil {
		producer.Close()
		return nil, err
	}
	s.client = client
	s.server = &http.Server{Addr: cfg.Address, Handler: s.Handler(), ReadHeaderTimeout: 5 * time.Second, WriteTimeout: 15 * time.Second, IdleTimeout: 60 * time.Second}
	return s, nil
}
func writeJSON(w http.ResponseWriter, v any) {
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(v); err != nil {
		log.Printf("HTTP response: %v", err)
	}
}
func getOnly(handler http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		handler(w, r)
	}
}
func (s *Service) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/vehicles", getOnly(func(w http.ResponseWriter, _ *http.Request) { writeJSON(w, s.engine.Vehicles()) }))
	mux.HandleFunc("/alerts", getOnly(func(w http.ResponseWriter, _ *http.Request) { writeJSON(w, s.engine.Alerts()) }))
	mux.HandleFunc("/stats", getOnly(func(w http.ResponseWriter, _ *http.Request) { writeJSON(w, s.engine.Stats()) }))
	mux.HandleFunc("/latencies", getOnly(func(w http.ResponseWriter, _ *http.Request) { writeJSON(w, s.engine.Latencies()) }))
	mux.HandleFunc("/healthz", getOnly(func(w http.ResponseWriter, _ *http.Request) {
		if !s.ready.Load() {
			http.Error(w, "Kafka assignment not ready", http.StatusServiceUnavailable)
			return
		}
		writeJSON(w, map[string]string{"status": "ready"})
	}))
	mux.HandleFunc("/ws", getOnly(s.websocket))
	registry := prometheus.NewRegistry()
	registry.MustRegister(s.engine.eventLatency, s.engine.alertLatency)
	for _, metric := range []struct {
		name, help string
		get        func() float64
	}{
		{"fleet_events_total", "Durably processed unique input events; rate() is events/s", func() float64 { return float64(s.engine.Stats().Processed) }},
		{"fleet_duplicate_events_total", "Duplicate input records suppressed", func() float64 { return float64(s.engine.Stats().Duplicates) }},
		{"fleet_rejected_events_total", "Invalid input records rejected and committed", func() float64 { return float64(s.engine.Stats().Rejected) }},
	} {
		registry.MustRegister(prometheus.NewCounterFunc(prometheus.CounterOpts{Name: metric.name, Help: metric.help}, metric.get))
	}
	registry.MustRegister(prometheus.NewGaugeFunc(prometheus.GaugeOpts{Name: "fleet_consumer_lag", Help: "Sum of broker end offsets minus group committed offsets, sampled every 100ms"}, func() float64 { return float64(s.engine.Stats().ConsumerLag) }))
	registry.MustRegister(prometheus.NewGaugeFunc(prometheus.GaugeOpts{Name: "fleet_max_consumer_lag", Help: "Largest successfully sampled group lag in this process"}, func() float64 { return float64(s.engine.Stats().MaxConsumerLag) }))
	mux.Handle("/metrics", promhttp.HandlerFor(registry, promhttp.HandlerOpts{}))
	return mux
}
func (s *Service) websocket(w http.ResponseWriter, r *http.Request) {
	conn, err := (&websocket.Upgrader{HandshakeTimeout: 5 * time.Second}).Upgrade(w, r, nil)
	if err != nil {
		return
	}
	defer conn.Close()
	done := make(chan struct{})

	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	ping := time.NewTicker(20 * time.Second)
	defer ping.Stop()
	conn.SetReadLimit(1024)
	_ = conn.SetReadDeadline(time.Now().Add(60 * time.Second))
	conn.SetPongHandler(func(string) error { return conn.SetReadDeadline(time.Now().Add(60 * time.Second)) })
	go func() {
		defer close(done)
		for {
			if _, _, err := conn.ReadMessage(); err != nil {
				return
			}
		}
	}()
	kind := "snapshot"
	for {
		_ = conn.SetWriteDeadline(time.Now().Add(5 * time.Second))
		if err := conn.WriteJSON(map[string]any{"type": kind, "vehicles": s.engine.Vehicles(), "alerts": s.engine.Alerts()}); err != nil {
			return
		}
		kind = "update"
		select {
		case <-done:
			return
		case <-s.closed:
			return
		case <-r.Context().Done():
			return
		case <-ticker.C:
		case <-ping.C:
			if err := conn.WriteControl(websocket.PingMessage, nil, time.Now().Add(time.Second)); err != nil {
				return
			}
		}
	}
}

// Run processes, persists, then commits each bounded poll. Rebalances are released
// only after the synchronous offset commit completes.
func (s *Service) Run(ctx context.Context) error {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	var wg sync.WaitGroup
	errorsCh := make(chan error, 4)
	if s.config.Address != "" {
		listener, err := net.Listen("tcp", s.config.Address)
		if err != nil {
			return err
		}
		wg.Add(1)
		go func() {
			defer wg.Done()
			err := s.server.Serve(listener)
			if err != nil && !errors.Is(err, http.ErrServerClosed) {
				errorsCh <- err
				cancel()
			}
		}()
	}
	defer func() {
		s.ready.Store(false)
		shutdown, done := context.WithTimeout(context.Background(), 5*time.Second)
		defer done()
		_ = s.server.Shutdown(shutdown)
		cancel()
		wg.Wait()
	}()
	pingCtx, pingCancel := context.WithTimeout(ctx, 15*time.Second)
	err := s.producer.Ping(pingCtx)
	pingCancel()
	if err != nil {
		return fmt.Errorf("broker readiness: %w", err)
	}
	for _, loop := range []func(context.Context) error{s.tickLoop, s.outboxLoop, s.lagLoop} {
		wg.Add(1)
		go func(loop func(context.Context) error) {
			defer wg.Done()
			if err := loop(ctx); err != nil {
				errorsCh <- err
				cancel()
			}
		}(loop)
	}
	for ctx.Err() == nil {
		pollCtx, pollCancel := context.WithTimeout(ctx, 200*time.Millisecond)
		fetches := s.client.PollRecords(pollCtx, 1000)
		pollCancel()
		var fetchErr error
		fetches.EachError(func(_ string, _ int32, err error) {
			if !errors.Is(err, context.DeadlineExceeded) && !errors.Is(err, context.Canceled) {
				fetchErr = err
			}
		})
		if fetchErr != nil {
			s.client.AllowRebalance()
			return fmt.Errorf("Kafka fetch: %w", fetchErr)
		}
		records := fetches.Records()
		if len(records) > 0 {
			if err := s.engine.Process(records); err != nil {
				s.client.AllowRebalance()
				return fmt.Errorf("persist input batch: %w", err)
			}
			commitCtx, commitCancel := context.WithTimeout(context.Background(), 10*time.Second)
			err := s.client.CommitRecords(commitCtx, records...)
			commitCancel()
			if err != nil {
				s.client.AllowRebalance()
				return fmt.Errorf("commit input offsets: %w", err)
			}
		}
		if s.positionsReady.Load() {
			s.ready.Store(true)
		}
		s.client.AllowRebalance()
	}
	select {
	case err := <-errorsCh:
		return err
	default:
		return nil
	}
}
func (s *Service) tickLoop(ctx context.Context) error {
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return nil
		case <-ticker.C:
			if err := s.engine.Tick(); err != nil {
				return err
			}
		}
	}
}
func (s *Service) outboxLoop(ctx context.Context) error {
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return nil
		case <-ticker.C:
			pending, err := s.engine.PendingAlerts()
			if err != nil {
				return err
			}
			for _, alert := range pending {
				raw, err := json.Marshal(alert)
				if err != nil {
					return err
				}
				result := s.producer.ProduceSync(ctx, &kgo.Record{Topic: AlertsTopic, Key: []byte(alert.VehicleID), Value: raw})
				if err := result.FirstErr(); err != nil {
					if ctx.Err() != nil {
						return nil
					}
					log.Printf("alert outbox retry: %v", err)
					break
				}
				if err := s.engine.MarkAlertSent(alert.ID); err != nil {
					return err
				}
			}
		}
	}
}
func (s *Service) lagLoop(ctx context.Context) error {
	ticker := time.NewTicker(100 * time.Millisecond)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return nil
		case <-ticker.C:
			if !s.positionsReady.Load() {
				continue
			}
			sampleCtx, cancel := context.WithTimeout(ctx, 2*time.Second)
			ends, err := s.admin.ListEndOffsets(sampleCtx, FramesTopic)
			if err != nil {
				cancel()
				continue
			}
			committed, err := s.admin.FetchOffsets(sampleCtx, s.config.Group)
			cancel()
			if err != nil {
				continue
			}
			var lag int64
			valid := true
			for topic, parts := range ends {
				for partition, end := range parts {
					if end.Err != nil {
						valid = false
						continue
					}
					offset, ok := committed.Lookup(topic, partition)
					if ok && offset.Err != nil {
						valid = false
						continue
					}
					// Before the first commit use the concrete position established at assignment.
					at := offset.At
					if !ok || at < 0 {
						s.initialMu.Lock()
						initial, found := s.initialOffsets[topic][partition]
						s.initialMu.Unlock()
						if !found || initial < 0 {
							valid = false
							continue
						}
						at = initial
					}
					if end.Offset > at {
						lag += end.Offset - at
					}
				}
			}
			if valid {
				s.engine.SetLag(lag)
			}
		}
	}
}
func (s *Service) Close() {
	s.closeOnce.Do(func() { close(s.closed); s.ready.Store(false); s.client.Close(); s.producer.Close() })
}
