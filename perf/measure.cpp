#include "core/mock_can_interface.h"
#include "core/socketcan_interface.h"
#include "gui/mainwindow.h"

#include <QApplication>
#include <QMetaObject>
#include <QTimer>
#include <algorithm>
#include <array>
#include <chrono>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <thread>

// Synthetic source for rate/ID sweeps. Native mock patterns remain untouched.
// Absolute deadlines preserve the offered rate; late frames catch up in bursts.
class PacedMock final : public ICANInterface {
public:
    PacedMock(int rate, int ids) : rate_(rate), ids_(ids) {}
    bool open(const std::string&) override { open_ = true; return true; }
    bool readFrame(can_frame& frame) override {
        if (!open_) return false;
        if (sequence_ == 0) start_ = std::chrono::steady_clock::now();
        std::this_thread::sleep_until(start_ + std::chrono::nanoseconds(
            sequence_ * 1000000000ULL / rate_));
        frame = {};
        frame.can_id = 0x100 + sequence_ % ids_;
        frame.can_dlc = 8;
        for (auto& byte : frame.data) {
            random_ ^= random_ << 13;
            random_ ^= random_ >> 17;
            random_ ^= random_ << 5;
            byte = static_cast<uint8_t>(random_);
        }
        ++sequence_;
        return true;
    }
    bool writeFrame(const can_frame&) override { return open_; }
    void close() override { open_ = false; }
    bool isOpen() const override { return open_; }
private:
    int rate_, ids_;
    bool open_{false};
    uint64_t sequence_{0};
    uint32_t random_{42};
    std::chrono::steady_clock::time_point start_;
};

int main(int argc, char** argv) {
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    try {
        int seconds = 60, rate = 0, ids = 12;
        std::string source = "mock", csv, assignments;
        for (int i = 1; i < argc; ++i) {
            std::string flag = argv[i];
            if (i + 1 == argc) throw std::runtime_error("missing option value");
            std::string value = argv[++i];
            if (flag == "--seconds") seconds = std::stoi(value);
            else if (flag == "--rate") rate = std::stoi(value);
            else if (flag == "--ids") ids = std::stoi(value);
            else if (flag == "--source") source = value;
            else if (flag == "--csv") csv = value;
            else if (flag == "--assignments") assignments = value;
            else throw std::runtime_error("unknown option: " + flag);
        }
        if (seconds < 1 || seconds > 86400 || rate < 0 || rate > 1000000 ||
            ids < 1 || ids > 2048 || csv.empty() ||
            (source != "mock" && source != "vcan0") ||
            (source == "mock" && rate == 0 && ids != 12))
            throw std::runtime_error("invalid options (CSV required; native mock has 12 IDs)");

        std::unique_ptr<ICANInterface> iface;
        if (source == "vcan0") iface = std::make_unique<SocketCANInterface>();
        else if (rate) iface = std::make_unique<PacedMock>(rate, ids);
        else iface = std::make_unique<MockCANInterface>();
        // Explicit source only: a failed vcan request must not silently become mock.
        if (!iface->open(source)) throw std::runtime_error("cannot open " + source);
        MainWindow window(iface.get(), source == "mock");
        if (!window.readerStarted()) throw std::runtime_error("reader thread did not start");
        window.resize(1280, 720);
        window.show();
        int status = 0;
        QTimer::singleShot(seconds * 1000, Qt::PreciseTimer, &app, [&] {
            try {
                window.stopReaderAndDrain();
                const double duration = window.measurementDuration();
                // Invoke the production GUI clustering slot (k=4, default seed=42).
                if (!QMetaObject::invokeMethod(&window, "onRunClustering", Qt::DirectConnection))
                    throw std::runtime_error("clustering invocation failed");
                auto snapshot = window.measurementSnapshot();
                std::sort(snapshot.begin(), snapshot.end(), [](const auto& a, const auto& b) {
                    return a.id < b.id;
                });
                std::array<uint64_t, 4> clusters{};
                uint64_t total = 0, assigned = 0;
                for (const auto& state : snapshot) {
                    total += state.message_count;
                    if (state.cluster_assignment >= 0 && state.cluster_assignment < 4) {
                        ++clusters[state.cluster_assignment];
                        ++assigned;
                    }
                }
                if (total != window.framesProcessed() || total != window.framesRead())
                    throw std::runtime_error("read/drain/database conservation failed");
                uint64_t overruns = 0, errors = 0;
                if (auto* socket = dynamic_cast<SocketCANInterface*>(iface.get())) {
                    overruns = socket->socketOverruns();
                    errors = socket->readErrors();
                }
                if (!assignments.empty()) {
                    std::ofstream out(assignments);
                    out << "source,workload,can_id_hex,frames,history_samples,cluster\n";
                    for (const auto& state : snapshot)
                        out << source << ',' << (rate ? "paced-random" : "native") << ",0x"
                            << std::hex << state.id << std::dec << ',' << state.message_count
                            << ',' << state.history.size() << ',' << state.cluster_assignment << '\n';
                    if (!out) throw std::runtime_error("cannot write assignments");
                }
                const bool header = !std::ifstream(csv).good() || std::ifstream(csv).peek() == EOF;
                std::ofstream out(csv, std::ios::app);
                if (header) out << "source,workload,target_fps,requested_ids,requested_seconds,duration_seconds,frames_read,frames_processed,frames_per_second,distinct_ids,queue_dropped,socket_overruns,dropped_total,read_errors,peak_queue_depth,blocked_pushes,clustered_signals,cluster0,cluster1,cluster2,cluster3\n";
                out << std::fixed << std::setprecision(9) << source << ','
                    << (source == "vcan0" ? "cangen" : rate ? "paced-random" : "native")
                    << ',' << rate << ',' << ids << ',' << seconds << ',' << duration
                    << ',' << window.framesRead() << ',' << total << ',' << total / duration
                    << ',' << snapshot.size() << ",0,";
                if (source == "mock") out << "NA"; else out << overruns;
                out << ',' << overruns << ',' << errors << ',' << window.peakQueueDepth()
                    << ',' << window.blockedPushes() << ',' << assigned;
                for (auto count : clusters) out << ',' << count;
                out << '\n';
                if (!out) throw std::runtime_error("cannot write CSV");
                std::cout << source << ": " << total << " processed in " << std::setprecision(12)
                          << duration << "s; " << total / duration << " frames/s; "
                          << snapshot.size() << " IDs; peak queue " << window.peakQueueDepth()
                          << "; clustered " << assigned << std::endl;
            } catch (const std::exception& error) {
                std::cerr << error.what() << '\n';
                status = 1;
            }
            app.quit();
        });
        app.exec();
        window.stopReaderAndDrain();
        iface->close();
        return status;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
