#ifndef FUZZER_H
#define FUZZER_H

#include "core/can_interface.h"
#include <atomic>
#include <pthread.h>
#include <cstdint>

// Fuzzing strategy modes
enum class FuzzMode {
    RANDOM,      // completely random bytes each frame
    SEQUENTIAL,  // increment a counter across data bytes
    BITFLIP,     // flip one bit at a time across all 64 data bits
    BOUNDARY     // cycle through boundary values: 0x00, 0xFF, 0x7F, 0x80, 0x01, 0xFE
};

// CAN fuzz testing engine.
// Runs in its own pthread, sends frames at a configurable rate.
class Fuzzer {
public:
    explicit Fuzzer(ICANInterface* iface);
    ~Fuzzer(); // calls stop() if still running

    // Start fuzzing the given CAN ID with the specified mode and inter-frame delay
    void start(uint32_t target_id, FuzzMode mode, int delay_ms = 100);

    // Stop the fuzzer thread (blocks until thread exits)
    void stop();

    // True if the fuzzer thread is currently running
    bool isRunning() const;

    // Total number of frames sent since start()
    uint64_t framesSent() const;

private:
    ICANInterface*       interface_;
    pthread_t            thread_;
    std::atomic<bool>    running_{ false };
    std::atomic<uint64_t> frames_sent_{ 0 };

    uint32_t  target_id_{ 0 };
    FuzzMode  mode_{ FuzzMode::RANDOM };
    int       delay_ms_{ 100 };

    // Internal state for stateful fuzz modes
    uint64_t seq_counter_{ 0 };
    int      bitflip_bit_{ 0 };
    int      boundary_idx_{ 0 };

    static void* fuzzThreadFunc(void* arg); // pthread entry point
    void         generateFrame(can_frame& frame);
};

#endif // FUZZER_H
