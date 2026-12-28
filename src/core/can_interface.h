#ifndef CAN_INTERFACE_H
#define CAN_INTERFACE_H

#include <string>
#include <cstdint>

// Use one canonical frame definition in every Linux translation unit.
// Other platforms can still build the mock interface without kernel headers.
#ifdef __linux__
#include <linux/can.h>
#elif !defined(CAN_FRAME_DEFINED)
#define CAN_FRAME_DEFINED
struct can_frame {
    uint32_t can_id;
    uint8_t  can_dlc;
    uint8_t  __pad;
    uint8_t  __res0;
    uint8_t  __res1;
    uint8_t  data[8];
};
#endif

// Abstract base class — ALL CAN access goes through this interface
class ICANInterface {
public:
    virtual ~ICANInterface() = default;

    // Open the interface (e.g., "vcan0", "can0", "mock0")
    virtual bool open(const std::string& interface_name) = 0;

    // Read the next frame (blocks until available)
    virtual bool readFrame(can_frame& frame) = 0;

    // Write a frame to the interface
    virtual bool writeFrame(const can_frame& frame) = 0;

    // Close the interface
    virtual void close() = 0;

    // Check if interface is open and operational
    virtual bool isOpen() const = 0;
};

#endif // CAN_INTERFACE_H
