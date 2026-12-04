#ifndef MOCK_CAN_INTERFACE_H
#define MOCK_CAN_INTERFACE_H

#include "can_interface.h"
#include <cstdint>
#include <chrono>
#include <vector>

// Simulated CAN signal descriptor
struct MockSignal {
    uint32_t can_id;
    int      interval_ms;   // send frequency in milliseconds
    int64_t  next_send_us;  // next scheduled send time (microseconds since open)
};

// MockCANInterface generates realistic patterned CAN data for 12 simulated signals.
// No CAN hardware required — the primary operating mode.
class MockCANInterface : public ICANInterface {
public:
    MockCANInterface();
    ~MockCANInterface() override;

    bool open(const std::string& interface_name) override;
    bool readFrame(can_frame& frame) override;
    bool writeFrame(const can_frame& frame) override;
    void close() override;
    bool isOpen() const override;

private:
    bool     open_{ false };
    double steer_angle_{0.0};
    std::chrono::steady_clock::time_point start_time_;

    // All 12 simulated signals with their schedules
    std::vector<MockSignal> signals_;

    // Returns microseconds elapsed since open()
    int64_t elapsedUs() const;

    // Fill a can_frame based on elapsed time and signal type
    void generateFrame(can_frame& frame, uint32_t can_id, double elapsed_sec);
};

#endif // MOCK_CAN_INTERFACE_H
