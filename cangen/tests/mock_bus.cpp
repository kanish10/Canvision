// Reads the simulated bus through the generated header and checks that every
// signal is in the range that mock_can_interface.cpp documents. This is what
// catches a DBC that has drifted from the code that sends the frames.
#include "../generated/canvision_can.h"
#include "core/mock_can_interface.h"

#include <chrono>
#include <cstdio>
#include <set>

static int failures = 0;

static void expect(bool ok, const char* what, double value) {
    if (!ok) {
        std::printf("FAIL %s = %g\n", what, value);
        failures++;
    }
}

int main() {
    MockCANInterface bus;
    bus.open("mock");
    const auto start = std::chrono::steady_clock::now();
    std::set<uint32_t> seen;
    float top_speed = 0.0f;
    for (int i = 0; i < 1500; i++) {
        can_frame frame;
        if (!bus.readFrame(frame)) return 1;
        seen.insert(frame.can_id);
        switch (frame.can_id) {
        case CV_SPEED_ID: {
            cv_speed m;
            cv_speed_unpack(&m, frame.data);
            float v = cv_speed_vehiclespeed_to_phys(m.vehiclespeed);
            expect(v >= 0.0f && v <= 200.0f, "speed", v);
            // The ramp climbs 13.3 km/h per second from a standstill, so a wrong
            // byte order or scale shows up at once.
            const std::chrono::duration<float> t = std::chrono::steady_clock::now() - start;
            expect(v <= 13.4f * t.count() + 0.1f, "speed ahead of the ramp", v);
            if (v > top_speed) top_speed = v;
            break;
        }
        case CV_ENGINE_ID: {
            cv_engine m;
            cv_engine_unpack(&m, frame.data);
            expect(m.enginespeed >= 800 && m.enginespeed <= 6000, "rpm", m.enginespeed);
            break;
        }
        case CV_STEERING_ID: {
            cv_steering m;
            cv_steering_unpack(&m, frame.data);
            expect(m.steeringangle >= -540 && m.steeringangle <= 540, "steering", m.steeringangle);
            break;
        }
        case CV_COOLANT_ID: {
            cv_coolant m;
            cv_coolant_unpack(&m, frame.data);
            expect(m.coolanttemp >= 20 && m.coolanttemp <= 90, "coolant", m.coolanttemp);
            break;
        }
        case CV_SEATBELTS_ID: {
            cv_seatbelts m;
            cv_seatbelts_unpack(&m, frame.data);
            expect(m.beltmask == 0xff, "belts", m.beltmask);
            break;
        }
        default:
            break;
        }
    }
    expect(top_speed > 1.0f, "top speed", top_speed);
    expect(seen.size() == 12, "distinct messages", static_cast<double>(seen.size()));
    std::printf("%s: 1500 frames, %zu messages, top speed %.1f km/h\n",
                failures ? "FAILED" : "ok", seen.size(), static_cast<double>(top_speed));
    return failures ? 1 : 0;
}
