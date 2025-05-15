#ifndef SIGNAL_DATABASE_H
#define SIGNAL_DATABASE_H

#include "can_interface.h"

#include <cstdint>
#include <string>
#include <vector>
#include <deque>
#include <unordered_map>
#include <pthread.h>

// State tracked for each unique CAN ID
struct CANSignalState {
    uint32_t id{ 0 };
    uint64_t message_count{ 0 };
    double   frequency{ 0.0 };             // messages per second (rolling)
    std::vector<uint8_t> last_data;        // most recent data bytes
    // Ring buffer: (timestamp_sec, data bytes)
    std::deque<std::pair<double, std::vector<uint8_t>>> history;
    std::string user_label;                // user-assigned display label
    int cluster_assignment{ -1 };          // assigned cluster index (-1 = unassigned)

    double first_seen_time{ 0.0 };
    double last_seen_time{ 0.0 };

    static constexpr size_t MAX_HISTORY = 500;
};

// Thread-safe store for all seen CAN signals.
// Updated by the reader thread, read by the GUI thread via getSnapshot().
class SignalDatabase {
public:
    SignalDatabase();
    ~SignalDatabase();

    // Update state for the given frame (called from reader thread)
    void update(const can_frame& frame);

    // Return a copy of all signal states (GUI calls this under lock)
    std::vector<CANSignalState> getSnapshot() const;

    // Assign a user label to an ID
    void setLabel(uint32_t id, const std::string& label);

    // Assign a cluster index to an ID (from k-means results)
    void setCluster(uint32_t id, int cluster);

    // Number of unique IDs seen
    size_t size() const;

    // Timestamp of application start (seconds since epoch)
    double startTime() const { return start_time_; }

private:
    std::unordered_map<uint32_t, CANSignalState> signals_;
    mutable pthread_mutex_t mutex_;
    double start_time_; // seconds since steady_clock epoch at construction
};

#endif // SIGNAL_DATABASE_H
