#include "signal_database.h"

#include <chrono>
#include <algorithm>

static double nowSec() {
    using namespace std::chrono;
    return duration_cast<duration<double>>(steady_clock::now().time_since_epoch()).count();
}

SignalDatabase::SignalDatabase()
    : start_time_(nowSec())
{
    pthread_mutex_init(&mutex_, nullptr);
}

SignalDatabase::~SignalDatabase() {
    pthread_mutex_destroy(&mutex_);
}

void SignalDatabase::update(const can_frame& frame) {
    double now = nowSec() - start_time_;

    pthread_mutex_lock(&mutex_);

    auto& state = signals_[frame.can_id];

    if (state.message_count == 0) {
        state.id              = frame.can_id;
        state.first_seen_time = now;
        state.user_label      = "";
    }

    state.message_count++;
    state.last_seen_time = now;

    // Update frequency: messages per second since first seen
    double elapsed = now - state.first_seen_time;
    if (elapsed > 0.0) {
        state.frequency = static_cast<double>(state.message_count) / elapsed;
    }

    // Update last data
    int dlc = std::min(static_cast<int>(frame.can_dlc), 8);
    state.last_data.assign(frame.data, frame.data + dlc);

    // Append to history ring buffer
    state.history.emplace_back(now, std::vector<uint8_t>(frame.data, frame.data + dlc));
    while (state.history.size() > CANSignalState::MAX_HISTORY) {
        state.history.pop_front();
    }

    pthread_mutex_unlock(&mutex_);
}

std::vector<CANSignalState> SignalDatabase::getSnapshot() const {
    pthread_mutex_lock(&mutex_);
    std::vector<CANSignalState> result;
    result.reserve(signals_.size());
    for (const auto& kv : signals_) {
        result.push_back(kv.second);
    }
    pthread_mutex_unlock(&mutex_);
    return result;
}

void SignalDatabase::setLabel(uint32_t id, const std::string& label) {
    pthread_mutex_lock(&mutex_);
    signals_[id].user_label = label;
    pthread_mutex_unlock(&mutex_);
}

void SignalDatabase::setCluster(uint32_t id, int cluster) {
    pthread_mutex_lock(&mutex_);
    if (signals_.count(id)) {
        signals_[id].cluster_assignment = cluster;
    }
    pthread_mutex_unlock(&mutex_);
}

size_t SignalDatabase::size() const {
    pthread_mutex_lock(&mutex_);
    size_t s = signals_.size();
    pthread_mutex_unlock(&mutex_);
    return s;
}
