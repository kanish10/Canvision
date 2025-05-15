#include "fuzzer.h"

#include <cstring>
#include <cstdlib>
#include <unistd.h>

static const uint8_t BOUNDARY_VALUES[] = { 0x00, 0xFF, 0x7F, 0x80, 0x01, 0xFE };
static const int NUM_BOUNDARY = 6;

Fuzzer::Fuzzer(ICANInterface* iface)
    : interface_(iface)
{
}

Fuzzer::~Fuzzer() {
    stop();
}

void Fuzzer::start(uint32_t target_id, FuzzMode mode, int delay_ms) {
    if (running_.load()) {
        stop();
    }

    target_id_    = target_id;
    mode_         = mode;
    delay_ms_     = delay_ms;
    frames_sent_  = 0;
    seq_counter_  = 0;
    bitflip_bit_  = 0;
    boundary_idx_ = 0;
    running_      = true;

    if (pthread_create(&thread_, nullptr, fuzzThreadFunc, this) != 0) {
        running_ = false;
    }
}

void Fuzzer::stop() {
    if (running_.exchange(false)) {
        pthread_join(thread_, nullptr);
    }
}

bool Fuzzer::isRunning() const {
    return running_.load();
}

uint64_t Fuzzer::framesSent() const {
    return frames_sent_.load();
}

void* Fuzzer::fuzzThreadFunc(void* arg) {
    auto* self = static_cast<Fuzzer*>(arg);

    while (self->running_.load()) {
        can_frame frame;
        self->generateFrame(frame);

        self->interface_->writeFrame(frame);
        self->frames_sent_++;

        usleep(static_cast<useconds_t>(self->delay_ms_) * 1000u);
    }

    return nullptr;
}

void Fuzzer::generateFrame(can_frame& frame) {
    std::memset(&frame, 0, sizeof(frame));
    frame.can_id  = target_id_;
    frame.can_dlc = 8;

    switch (mode_) {
        case FuzzMode::RANDOM:
            for (int i = 0; i < 8; i++) {
                frame.data[i] = static_cast<uint8_t>(rand() & 0xFF);
            }
            break;

        case FuzzMode::SEQUENTIAL: {
            uint64_t counter = seq_counter_++;
            for (int i = 7; i >= 0; i--) {
                frame.data[i] = static_cast<uint8_t>(counter & 0xFF);
                counter >>= 8;
            }
            break;
        }

        case FuzzMode::BITFLIP: {
            // Start from all-zero frame, flip one bit
            int bit = bitflip_bit_ % 64;
            bitflip_bit_ = (bitflip_bit_ + 1) % 64;
            int byte_idx = bit / 8;
            int bit_idx  = bit % 8;
            frame.data[byte_idx] = static_cast<uint8_t>(1 << bit_idx);
            break;
        }

        case FuzzMode::BOUNDARY: {
            uint8_t val = BOUNDARY_VALUES[boundary_idx_ % NUM_BOUNDARY];
            boundary_idx_ = (boundary_idx_ + 1) % NUM_BOUNDARY;
            for (int i = 0; i < 8; i++) {
                frame.data[i] = val;
            }
            break;
        }
    }
}
