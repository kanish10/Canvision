#ifndef SOCKETCAN_INTERFACE_H
#define SOCKETCAN_INTERFACE_H

#include "can_interface.h"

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

private:
    int sockfd_{ -1 };
};

#endif // SOCKETCAN_INTERFACE_H
