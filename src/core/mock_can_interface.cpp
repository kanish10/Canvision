#include "mock_can_interface.h"

#include <cmath>
#include <cstdlib>
#include <cstring>
#include <unistd.h>
#include <algorithm>

// CAN IDs for simulated signals
static constexpr uint32_t ID_SPEED    = 0x0B6;
static constexpr uint32_t ID_RPM      = 0x1A4;
static constexpr uint32_t ID_STEER    = 0x2C1;
static constexpr uint32_t ID_BRAKE    = 0x3D0;
static constexpr uint32_t ID_THROTTLE = 0x3E0;
static constexpr uint32_t ID_COOLANT  = 0x410;
static constexpr uint32_t ID_OIL      = 0x420;
static constexpr uint32_t ID_TURN     = 0x500;
static constexpr uint32_t ID_LIGHTS   = 0x501;
static constexpr uint32_t ID_DOOR     = 0x610;
static constexpr uint32_t ID_SEATBELT = 0x620;
static constexpr uint32_t ID_OBD      = 0x7E0;

MockCANInterface::MockCANInterface() {}

MockCANInterface::~MockCANInterface() {
    close();
}

bool MockCANInterface::open(const std::string& /*interface_name*/) {
    start_time_ = std::chrono::steady_clock::now();
    open_ = true;

    // Define all 12 signals with their intervals (milliseconds)
    signals_ = {
        { ID_SPEED,    10, 0 },
        { ID_RPM,      10, 0 },
        { ID_STEER,    10, 0 },
        { ID_BRAKE,    20, 0 },
        { ID_THROTTLE, 20, 0 },
        { ID_COOLANT, 100, 0 },
        { ID_OIL,     100, 0 },
        { ID_TURN,    500, 0 },
        { ID_LIGHTS,  500, 0 },
        { ID_DOOR,    500, 0 },
        { ID_SEATBELT,500, 0 },
        { ID_OBD,    1000, 0 },
    };

    // Stagger initial send times slightly to spread load
    int64_t offset = 0;
    for (auto& sig : signals_) {
        sig.next_send_us = offset;
        offset += 500; // 0.5ms between initial sends
    }

    return true;
}

bool MockCANInterface::readFrame(can_frame& frame) {
    if (!open_) return false;

    while (true) {
        int64_t now_us = elapsedUs();

        // Find the signal that is due soonest
        MockSignal* due = nullptr;
        int64_t earliest = INT64_MAX;
        for (auto& sig : signals_) {
            if (sig.next_send_us < earliest) {
                earliest = sig.next_send_us;
                due = &sig;
            }
        }

        if (!due) return false;

        // Sleep until it's time to send
        if (earliest > now_us) {
            int64_t sleep_us = earliest - now_us;
            if (sleep_us > 0) {
                usleep(static_cast<useconds_t>(sleep_us));
            }
        }

        double elapsed_sec = static_cast<double>(elapsedUs()) / 1e6;

        generateFrame(frame, due->can_id, elapsed_sec);
        due->next_send_us = elapsedUs() + static_cast<int64_t>(due->interval_ms) * 1000;

        return true;
    }
}

bool MockCANInterface::writeFrame(const can_frame& /*frame*/) {
    // Mock interface silently accepts writes (used by fuzzer in mock mode)
    return open_;
}

void MockCANInterface::close() {
    open_ = false;
    signals_.clear();
}

bool MockCANInterface::isOpen() const {
    return open_;
}

int64_t MockCANInterface::elapsedUs() const {
    auto now = std::chrono::steady_clock::now();
    return std::chrono::duration_cast<std::chrono::microseconds>(now - start_time_).count();
}

void MockCANInterface::generateFrame(can_frame& frame, uint32_t can_id, double t) const {
    std::memset(&frame, 0, sizeof(frame));
    frame.can_id  = can_id;
    frame.can_dlc = 8;

    const double PI = 3.14159265358979323846;

    switch (can_id) {
        case ID_SPEED: {
            // Ramp 0→200→0 with 30-second period, scaled ×0.01 (stored as uint16 big-endian)
            // Value range: 0–20000 (represents 0–200.00)
            double period = 30.0;
            double phase  = std::fmod(t, period) / period; // 0..1
            double speed_raw;
            if (phase < 0.5)
                speed_raw = phase * 2.0 * 200.0; // 0→200
            else
                speed_raw = (1.0 - phase) * 2.0 * 200.0; // 200→0
            uint16_t val = static_cast<uint16_t>(speed_raw * 100.0); // ×0.01 scale → store ×100
            frame.data[0] = (val >> 8) & 0xFF;
            frame.data[1] = val & 0xFF;
            break;
        }
        case ID_RPM: {
            // Sine wave 800–6000 RPM, 5-second period
            double rpm = 800.0 + 2600.0 * (1.0 + std::sin(2.0 * PI * t / 5.0));
            uint16_t val = static_cast<uint16_t>(rpm);
            frame.data[0] = (val >> 8) & 0xFF;
            frame.data[1] = val & 0xFF;
            break;
        }
        case ID_STEER: {
            // Random walk, bounded ±540°, signed 16-bit big-endian
            // Use a deterministic pseudo-random walk based on time
            static double steer_angle = 0.0;
            // Advance by a small random-like step each call
            double step = std::sin(t * 7.3) * 8.0 + std::cos(t * 3.1) * 5.0;
            steer_angle += step;
            // Clamp
            steer_angle = std::max(-540.0, std::min(540.0, steer_angle));
            auto raw = static_cast<int16_t>(steer_angle);
            auto uval = static_cast<uint16_t>(raw);
            frame.data[0] = (uval >> 8) & 0xFF;
            frame.data[1] = uval & 0xFF;
            break;
        }
        case ID_BRAKE: {
            // Mostly 0, random spikes to 200+
            // Spike when sin of a slow function crosses a threshold
            double spike_trigger = std::sin(t * 0.7) * std::sin(t * 3.3);
            if (spike_trigger > 0.85) {
                double spike_val = 150.0 + 100.0 * (spike_trigger - 0.85) / 0.15;
                frame.data[0] = static_cast<uint8_t>(std::min(255.0, spike_val));
            } else {
                frame.data[0] = 0x00;
            }
            break;
        }
        case ID_THROTTLE: {
            // Sine with phase offset (correlated with RPM), 0–255
            double val = 127.5 + 127.5 * std::sin(2.0 * PI * t / 5.0 + 0.3);
            frame.data[0] = static_cast<uint8_t>(val);
            break;
        }
        case ID_COOLANT: {
            // Slow ramp 20→90°C over 60 seconds, then holds
            double temp;
            if (t < 60.0)
                temp = 20.0 + (70.0 * t / 60.0);
            else
                temp = 90.0;
            frame.data[0] = static_cast<uint8_t>(temp);
            break;
        }
        case ID_OIL: {
            // Constant ~180 ± 10 noise
            double noise = std::sin(t * 17.3) * 5.0 + std::cos(t * 29.1) * 5.0;
            frame.data[0] = static_cast<uint8_t>(180.0 + noise);
            break;
        }
        case ID_TURN: {
            // Binary toggle every 2 seconds
            int toggle = static_cast<int>(t / 2.0) & 1;
            frame.data[0] = toggle ? 0x01 : 0x00;
            break;
        }
        case ID_LIGHTS: {
            // Binary toggle every 5 seconds
            int toggle = static_cast<int>(t / 5.0) & 1;
            frame.data[0] = toggle ? 0x02 : 0x00;
            break;
        }
        case ID_DOOR: {
            // Bitmask, rare changes every ~30 seconds
            // Cycle through a fixed set of states
            static const uint8_t door_states[] = { 0x00, 0x01, 0x03, 0x02, 0x06, 0x0E, 0x0F, 0x00 };
            int idx = static_cast<int>(t / 30.0) % 8;
            frame.data[0] = door_states[idx];
            break;
        }
        case ID_SEATBELT: {
            // Always 0xFF
            frame.data[0] = 0xFF;
            break;
        }
        case ID_OBD: {
            // Full random noise (deterministic pseudo-random based on time)
            for (int i = 0; i < 8; i++) {
                double noise = std::sin(t * (13.7 + i * 7.3) + i * 2.1) * 128.0 + 128.0;
                frame.data[i] = static_cast<uint8_t>(noise);
            }
            break;
        }
        default:
            break;
    }
}
