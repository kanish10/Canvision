#ifndef SOCKETCAN_INTERFACE_H
#define SOCKETCAN_INTERFACE_H

#include "can_interface.h"
#include <atomic>

// Real SocketCAN interface for Linux — secondary to mock mode.
// Requires a real or virtual CAN interface (e.g., vcan0, can0).
class SocketCANInterface : public ICANInterface {
public:
    SocketCANInterface();
    ~SocketCANInterface() override;

    bool open(const std::string& interface_name) override;
    bool readFrame(can_frame& frame) override;
    bool writeFrame(const can_frame& frame) override;
    void close() override;
    bool isOpen() const override;
    uint64_t socketOverruns() const { return socket_overruns_.load(); }
    uint64_t readErrors() const { return read_errors_.load(); }

private:
    int sockfd_{ -1 };
    std::atomic<uint64_t> socket_overruns_{0};
    std::atomic<uint64_t> read_errors_{0};
    uint32_t last_overflow_{0};
};

#endif // SOCKETCAN_INTERFACE_H
