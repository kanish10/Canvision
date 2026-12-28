package main

import (
	"context"
	"flag"
	"log"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"

	"github.com/kanish10/Canvision/fleet-monitor/monitor"
)

func env(name, fallback string) string {
	if value := os.Getenv(name); value != "" {
		return value
	}
	return fallback
}
func main() {
	brokers := flag.String("brokers", env("BROKERS", "localhost:9092"), "comma-separated Kafka bootstrap brokers")
	group := flag.String("group", env("CONSUMER_GROUP", "canvision-fleet"), "Kafka consumer group")
	address := flag.String("address", env("HTTP_ADDR", ":8090"), "REST, WebSocket and Prometheus listen address")
	state := flag.String("state-file", env("STATE_FILE", "fleet.db"), "durable bbolt state path")
	captureDefault, _ := strconv.ParseBool(env("CAPTURE_LATENCIES", "false"))
	capture := flag.Bool("capture-latencies", captureDefault, "retain every exact latency in memory for a bounded benchmark")
	atEnd := flag.Bool("start-at-end", false, "new group starts at end (default: earliest); existing committed offsets always resume")
	flag.Parse()
	if flag.NArg() != 0 {
		log.Fatal("unexpected positional arguments")
	}
	if err := os.MkdirAll(filepath.Dir(*state), 0750); err != nil {
		log.Fatal(err)
	}
	engine, err := monitor.Open(*state, nil)
	if err != nil {
		log.Fatal(err)
	}
	defer engine.Close()
	engine.SetCaptureLatencies(*capture)
	service, err := monitor.NewService(monitor.Config{Brokers: strings.Split(*brokers, ","), Group: *group, Address: *address, StartAtEnd: *atEnd}, engine)
	if err != nil {
		log.Fatal(err)
	}
	defer service.Close()
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	log.Printf("fleet monitor listening on %s; group=%s; capture_latencies=%v", *address, *group, *capture)
	if err := service.Run(ctx); err != nil {
		log.Fatal(err)
	}
}
