#ifdef __linux__
#include <sys/socket.h>
#include <sys/ioctl.h>
#include <net/if.h>
#include <unistd.h>
#include <linux/can.h>
#include <linux/can/raw.h>
#endif

#include "socketcan_interface.h"

#include <cstdio>
#include <cstring>
#include <cerrno>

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

    int enabled = 1;
    timeval timeout{0, 100000};
    if (::setsockopt(sockfd_, SOL_SOCKET, SO_RXQ_OVFL, &enabled, sizeof(enabled)) < 0 ||
        ::setsockopt(sockfd_, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) < 0) {
        std::perror("SocketCAN: receive instrumentation setup");
        close();
        return false;
    }
    socket_overruns_ = 0;
    read_errors_ = 0;
    last_overflow_ = 0;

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
    iovec iov{&frame, sizeof(frame)};
    alignas(cmsghdr) char control[CMSG_SPACE(sizeof(uint32_t))]{};
    msghdr msg{};
    msg.msg_iov = &iov;
    msg.msg_iovlen = 1;
    msg.msg_control = control;
    msg.msg_controllen = sizeof(control);
    ssize_t nbytes = ::recvmsg(sockfd_, &msg, 0);
    if (nbytes < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR))
        return false;
    if (nbytes < static_cast<ssize_t>(sizeof(frame))) {
        read_errors_.fetch_add(1, std::memory_order_relaxed);
        fprintf(stderr, "SocketCAN: read() returned %zd\n", nbytes);
        return false;
    }
    for (auto* cmsg = CMSG_FIRSTHDR(&msg); cmsg; cmsg = CMSG_NXTHDR(&msg, cmsg)) {
        if (cmsg->cmsg_level == SOL_SOCKET && cmsg->cmsg_type == SO_RXQ_OVFL &&
            cmsg->cmsg_len >= CMSG_LEN(sizeof(uint32_t))) {
            uint32_t cumulative;
            std::memcpy(&cumulative, CMSG_DATA(cmsg), sizeof(cumulative));
            socket_overruns_.fetch_add(static_cast<uint32_t>(cumulative - last_overflow_),
                                       std::memory_order_relaxed);
            last_overflow_ = cumulative;
        }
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
