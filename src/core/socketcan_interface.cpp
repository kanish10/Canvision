// Include linux/can.h before our headers to prevent struct can_frame redefinition.
// We then define CAN_FRAME_DEFINED so can_interface.h skips its own definition.
#ifdef __linux__
#include <sys/socket.h>
#include <sys/ioctl.h>
#include <net/if.h>
#include <unistd.h>
#include <linux/can.h>
#include <linux/can/raw.h>
// Prevent can_interface.h from redefining can_frame now that linux/can.h has defined it
#define CAN_FRAME_DEFINED
#endif

#include "socketcan_interface.h"

#include <cstdio>
#include <cstring>

SocketCANInterface::SocketCANInterface() {}

SocketCANInterface::~SocketCANInterface() {
    close();
}

bool SocketCANInterface::open(const std::string& interface_name) {
#ifdef __linux__
    sockfd_ = ::socket(PF_CAN, SOCK_RAW, CAN_RAW);
    if (sockfd_ < 0) {
        fprintf(stderr, "SocketCAN: socket() failed for %s\n", interface_name.c_str());
        return false;
    }

    struct ifreq ifr;
    std::memset(&ifr, 0, sizeof(ifr));
    std::strncpy(ifr.ifr_name, interface_name.c_str(), IFNAMSIZ - 1);

    if (::ioctl(sockfd_, SIOCGIFINDEX, &ifr) < 0) {
        fprintf(stderr, "SocketCAN: ioctl SIOCGIFINDEX failed for %s\n", interface_name.c_str());
        ::close(sockfd_);
        sockfd_ = -1;
        return false;
    }

    struct sockaddr_can addr;
    std::memset(&addr, 0, sizeof(addr));
    addr.can_family  = AF_CAN;
    addr.can_ifindex = ifr.ifr_ifindex;

    if (::bind(sockfd_, reinterpret_cast<struct sockaddr*>(&addr), sizeof(addr)) < 0) {
        fprintf(stderr, "SocketCAN: bind() failed for %s\n", interface_name.c_str());
        ::close(sockfd_);
        sockfd_ = -1;
        return false;
    }

    return true;
#else
    (void)interface_name;
    fprintf(stderr, "SocketCAN: not supported on this platform\n");
    return false;
#endif
}

bool SocketCANInterface::readFrame(can_frame& frame) {
#ifdef __linux__
    if (sockfd_ < 0) return false;

    // On Linux, can_frame IS the kernel struct (included above)
    ssize_t nbytes = ::read(sockfd_, &frame, sizeof(frame));
    if (nbytes < static_cast<ssize_t>(sizeof(frame))) {
        fprintf(stderr, "SocketCAN: read() returned %zd\n", nbytes);
        return false;
    }
    return true;
#else
    (void)frame;
    return false;
#endif
}

bool SocketCANInterface::writeFrame(const can_frame& frame) {
#ifdef __linux__
    if (sockfd_ < 0) return false;

    ssize_t nbytes = ::write(sockfd_, &frame, sizeof(frame));
    return nbytes == static_cast<ssize_t>(sizeof(frame));
#else
    (void)frame;
    return false;
#endif
}

void SocketCANInterface::close() {
#ifdef __linux__
    if (sockfd_ >= 0) {
        ::close(sockfd_);
        sockfd_ = -1;
    }
#endif
}

bool SocketCANInterface::isOpen() const {
    return sockfd_ >= 0;
}
