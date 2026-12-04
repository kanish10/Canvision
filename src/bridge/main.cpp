#include "core/mock_can_interface.h"
#include "core/socketcan_interface.h"

#include <librdkafka/rdkafka.h>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <csignal>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <random>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {
using Clock = std::chrono::steady_clock;
volatile std::sig_atomic_t interrupted = 0;
void onSignal(int) { interrupted = 1; }

struct Options {
    std::string brokers{"localhost:9092"};
    std::string vehicle_id{"vehicle"};
    std::string interface_name;
    std::string session_id;
    std::string stats_file;
    unsigned vehicles{1};
    double rate{100.0};
    double seconds{0.0};
};

std::string jsonString(const std::string& value) {
    std::ostringstream out;
    out << '"';
    for (unsigned char c : value) {
        switch (c) {
        case '"': out << "\\\""; break;
        case '\\': out << "\\\\"; break;
        case '\b': out << "\\b"; break;
        case '\f': out << "\\f"; break;
        case '\n': out << "\\n"; break;
        case '\r': out << "\\r"; break;
        case '\t': out << "\\t"; break;
        default:
            // Escape non-ASCII bytes too, so malformed CLI UTF-8 cannot emit
            // invalid JSON. Identity flags are restricted to printable ASCII.
            if (c < 0x20 || c >= 0x7f)
                out << "\\u00" << std::hex << std::setw(2) << std::setfill('0')
                    << static_cast<unsigned>(c) << std::dec;
            else out << c;
        }
    }
    return out.str() + '"';
}

double positiveNumber(const std::string& value, const std::string& flag, bool zero = false) {
    size_t used = 0;
    double number = std::stod(value, &used);
    if (used != value.size() || !std::isfinite(number) || number < 0 || (!zero && number == 0))
        throw std::runtime_error("invalid " + flag);
    return number;
}

void validateIdentity(const std::string& identity, const std::string& flag) {
    if (identity.empty() || identity.size() > 200 ||
        std::any_of(identity.begin(), identity.end(), [](unsigned char c) { return c < 0x20 || c > 0x7e; }))
        throw std::runtime_error(flag + " must contain 1..200 printable ASCII characters");
}

Options parseOptions(int argc, char** argv) {
    Options options;
    for (int i = 1; i < argc; ++i) {
        const std::string flag = argv[i];
        if (flag == "--help") {
            std::cout << "canvision-bridge [--brokers HOST:PORT] [--vehicle-id ID] [--vehicles N]\n"
                         "  [--rate PER_VEHICLE_FPS] [--seconds SECONDS] [--session-id ID]\n"
                         "  [--stats-file FILE] [--interface SOCKETCAN_INTERFACE]\n"
                         "Default source: native mock. --interface selects SocketCAN (one vehicle).\n"
                         "--rate caps reads per vehicle; --seconds 0 runs until SIGINT/SIGTERM.\n";
            std::exit(0);
        }
        if (i + 1 >= argc) throw std::runtime_error("missing value for " + flag);
        const std::string value = argv[++i];
        if (flag == "--brokers") options.brokers = value;
        else if (flag == "--vehicle-id") options.vehicle_id = value;
        else if (flag == "--session-id") options.session_id = value;
        else if (flag == "--stats-file") options.stats_file = value;
        else if (flag == "--interface") options.interface_name = value;
        else if (flag == "--rate") options.rate = positiveNumber(value, flag);
        else if (flag == "--seconds") options.seconds = positiveNumber(value, flag, true);
        else if (flag == "--vehicles") {
            const double number = positiveNumber(value, flag);
            if (number > 10000 || std::floor(number) != number) throw std::runtime_error("invalid --vehicles");
            options.vehicles = static_cast<unsigned>(number);
        } else throw std::runtime_error("unknown flag: " + flag);
    }
    validateIdentity(options.vehicle_id, "--vehicle-id");
    if (options.brokers.empty() || options.rate > 1000000 || options.seconds > 86400 * 365.)
        throw std::runtime_error("invalid broker, rate, or duration");
    if (!options.interface_name.empty() && options.vehicles != 1)
        throw std::runtime_error("SocketCAN requires --vehicles 1");
    if (options.session_id.empty()) {
        std::random_device random;
        std::ostringstream id;
        id << std::hex << std::chrono::system_clock::now().time_since_epoch().count()
           << '-' << random() << '-' << random();
        options.session_id = id.str();
    }
    validateIdentity(options.session_id, "--session-id");
    return options;
}

struct Vehicle {
    std::string id;
    std::unique_ptr<ICANInterface> interface;
    std::atomic<uint64_t> accepted{0}, delivered{0}, failed{0}, enqueue_errors{0};
    uint64_t last_sequence{0}; // Only read after its reader thread joins.
};

void onDelivery(rd_kafka_t*, const rd_kafka_message_t* message, void*) {
    auto* vehicle = static_cast<Vehicle*>(message->_private);
    if (message->err) vehicle->failed.fetch_add(1, std::memory_order_relaxed);
    else vehicle->delivered.fetch_add(1, std::memory_order_relaxed);
}

std::string payload(const Options& options, const Vehicle& vehicle,
                    const can_frame& frame, uint64_t sequence) {
    const auto timestamp = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();
    std::ostringstream out;
    // SocketCAN stores frame-kind bits above the arbitration ID. Transport
    // them separately so an extended/RTR/error frame cannot masquerade as a
    // standard mock speed signal in downstream decoders.
    const uint32_t flags = frame.can_id & 0xe0000000u;
    const uint32_t arbitration_id = frame.can_id &
        ((flags & 0xa0000000u) ? 0x1fffffffu : 0x7ffu);
    out << "{\"vehicle_id\":" << jsonString(vehicle.id)
        << ",\"session_id\":" << jsonString(options.session_id)
        << ",\"sequence\":" << sequence
        << ",\"can_id\":" << arbitration_id
        << ",\"can_flags\":" << flags
        << ",\"dlc\":" << static_cast<unsigned>(frame.can_dlc)
        << ",\"data\":[";
    for (unsigned i = 0; i < frame.can_dlc; ++i) {
        if (i) out << ',';
        out << static_cast<unsigned>(frame.data[i]);
    }
    out << "],\"produce_timestamp_ns\":" << timestamp << '}';
    return out.str();
}

void produceVehicle(rd_kafka_t* producer, const Options& options,
                    Vehicle& vehicle, std::atomic<bool>& running) {
    auto next = Clock::now();
    const auto interval = std::chrono::duration_cast<Clock::duration>(
        std::chrono::duration<double>(1.0 / options.rate));
    while (running.load(std::memory_order_relaxed)) {
        // Short sleeps permit shutdown even at extremely low configured rates.
        while (running.load(std::memory_order_relaxed) && Clock::now() < next)
            std::this_thread::sleep_for(std::min(next - Clock::now(),
                std::chrono::duration_cast<Clock::duration>(std::chrono::milliseconds(10))));
        if (!running.load(std::memory_order_relaxed)) break;
        can_frame frame{};
        if (!vehicle.interface->readFrame(frame)) continue;
        if (frame.can_dlc > 8) {
            vehicle.enqueue_errors.fetch_add(1);
            running = false;
            break;
        }
        const uint64_t sequence = vehicle.last_sequence + 1;
        const std::string json = payload(options, vehicle, frame, sequence);
        bool accepted = false;
        while (running.load(std::memory_order_relaxed)) {
            const auto error = rd_kafka_producev(producer,
                RD_KAFKA_V_TOPIC("vehicle.can.frames"),
                RD_KAFKA_V_MSGFLAGS(RD_KAFKA_MSG_F_COPY),
                RD_KAFKA_V_KEY(vehicle.id.data(), vehicle.id.size()),
                RD_KAFKA_V_VALUE(const_cast<char*>(json.data()), json.size()),
                RD_KAFKA_V_OPAQUE(&vehicle), RD_KAFKA_V_END);
            if (!error) {
                accepted = true;
                vehicle.last_sequence = sequence;
                vehicle.accepted.fetch_add(1, std::memory_order_relaxed);
                break;
            }
            if (error == RD_KAFKA_RESP_ERR__QUEUE_FULL) {
                rd_kafka_poll(producer, 10);
                continue;
            }
            std::cerr << "Kafka enqueue failed for " << vehicle.id << ": "
                      << rd_kafka_err2str(error) << '\n';
            vehicle.enqueue_errors.fetch_add(1);
            running = false;
            break;
        }
        if (!accepted) break;
        // A cap, not a catch-up generator: never burst to recover time spent
        // waiting for the native mock schedule, socket, or producer queue.
        next = std::max(next + interval, Clock::now());
    }
}

void writeStats(const Options& options, const std::vector<std::unique_ptr<Vehicle>>& vehicles,
                double duration) {
    uint64_t accepted = 0, delivered = 0, failed = 0, enqueue_errors = 0;
    for (const auto& vehicle : vehicles) {
        accepted += vehicle->accepted.load();
        delivered += vehicle->delivered.load();
        failed += vehicle->failed.load();
        enqueue_errors += vehicle->enqueue_errors.load();
    }
    std::ostringstream out;
    out << std::setprecision(12) << "{\"source\":"
        << jsonString(options.interface_name.empty() ? "mock" : "socketcan")
        << ",\"vehicle_count\":" << vehicles.size()
        << ",\"configured_rate_per_vehicle\":" << options.rate
        << ",\"accepted\":" << accepted << ",\"delivered\":" << delivered
        << ",\"failed\":" << failed << ",\"enqueue_errors\":" << enqueue_errors
        << ",\"duration_seconds\":" << duration
        << ",\"session_id\":" << jsonString(options.session_id) << ",\"per_vehicle\":{";
    for (size_t i = 0; i < vehicles.size(); ++i) {
        if (i) out << ',';
        const auto& vehicle = vehicles[i];
        out << jsonString(vehicle->id) << ":{\"accepted\":" << vehicle->accepted.load()
            << ",\"delivered\":" << vehicle->delivered.load()
            << ",\"failed\":" << vehicle->failed.load()
            << ",\"last_sequence\":" << vehicle->last_sequence << '}';
    }
    out << "}}\n";
    std::cout << out.str();
    if (!options.stats_file.empty()) {
        std::ofstream stats(options.stats_file);
        stats << out.str();
        if (!stats) throw std::runtime_error("cannot write --stats-file");
    }
}
} // namespace

int main(int argc, char** argv) {
    try {
        const Options options = parseOptions(argc, argv);
        std::vector<std::unique_ptr<Vehicle>> vehicles;
        for (unsigned i = 0; i < options.vehicles; ++i) {
            auto vehicle = std::make_unique<Vehicle>();
            vehicle->id = options.vehicles == 1 ? options.vehicle_id : options.vehicle_id + '-' + std::to_string(i + 1);
            if (options.interface_name.empty()) vehicle->interface = std::make_unique<MockCANInterface>();
            else vehicle->interface = std::make_unique<SocketCANInterface>();
            if (!vehicle->interface->open(options.interface_name.empty() ? "mock" : options.interface_name))
                throw std::runtime_error("cannot open CAN source; no mock fallback");
            vehicles.push_back(std::move(vehicle));
        }
        rd_kafka_conf_t* config = rd_kafka_conf_new();
        char error[512];
        auto set = [&](const char* name, const std::string& value) {
            if (rd_kafka_conf_set(config, name, value.c_str(), error, sizeof(error)) != RD_KAFKA_CONF_OK)
                throw std::runtime_error(std::string(name) + ": " + error);
        };
        set("bootstrap.servers", options.brokers);
        set("enable.idempotence", "true");
        set("acks", "all");
        set("client.id", "canvision-bridge");
        set("linger.ms", "5");
        set("message.timeout.ms", "15000");
        rd_kafka_conf_set_dr_msg_cb(config, onDelivery);
        rd_kafka_t* raw = rd_kafka_new(RD_KAFKA_PRODUCER, config, error, sizeof(error));
        if (!raw) {
            rd_kafka_conf_destroy(config);
            throw std::runtime_error(std::string("producer setup: ") + error);
        }
        std::unique_ptr<rd_kafka_t, decltype(&rd_kafka_destroy)> producer(raw, rd_kafka_destroy);
        std::signal(SIGINT, onSignal);
        std::signal(SIGTERM, onSignal);
        std::atomic<bool> running{true};
        std::vector<std::thread> readers;
        const auto start = Clock::now();
        try {
            for (auto& vehicle : vehicles)
                readers.emplace_back(produceVehicle, producer.get(), std::cref(options),
                                     std::ref(*vehicle), std::ref(running));
        } catch (...) {
            running = false;
            for (auto& reader : readers) reader.join();
            throw;
        }
        while (running.load() && !interrupted &&
               (!options.seconds || std::chrono::duration<double>(Clock::now() - start).count() < options.seconds))
            rd_kafka_poll(producer.get(), 50);
        running = false;
        for (auto& reader : readers) reader.join();
        const auto flush = rd_kafka_flush(producer.get(), 30000);
        if (flush) {
            std::cerr << "Kafka flush failed: " << rd_kafka_err2str(flush) << '\n';
            rd_kafka_purge(producer.get(), RD_KAFKA_PURGE_F_QUEUE | RD_KAFKA_PURGE_F_INFLIGHT);
            rd_kafka_poll(producer.get(), 0);
        }
        const auto duration = std::chrono::duration<double>(Clock::now() - start).count();
        writeStats(options, vehicles, duration);
        for (const auto& vehicle : vehicles) vehicle->interface->close();
        const bool failed = flush || std::any_of(vehicles.begin(), vehicles.end(), [](const auto& vehicle) {
            return vehicle->failed.load() || vehicle->enqueue_errors.load() ||
                   vehicle->accepted.load() != vehicle->delivered.load();
        });
        return failed ? 1 : 0;
    } catch (const std::exception& error) {
        std::cerr << "canvision-bridge: " << error.what() << '\n';
        return 1;
    }
}
