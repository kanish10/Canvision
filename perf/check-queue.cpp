// Verify the measurement semantics of the existing blocking queue.
// Build: g++ -std=c++17 -O2 -pthread -Isrc perf/check-queue.cpp -o build/check-queue
#include "core/thread_safe_queue.h"
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <thread>

static void require(bool condition) {
    if (!condition) {
        std::cerr << "FAIL: blocking queue counter/accounting check\n";
        std::abort();
    }
}

int main() {
    ThreadSafeQueue<int> queue(2);
    queue.push(1);
    queue.push(2);
    std::thread producer([&] { queue.push(3); });
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (queue.blockedPushes() == 0 && std::chrono::steady_clock::now() < deadline)
        std::this_thread::yield();
    require(queue.blockedPushes() == 1);
    require(queue.size() == 2 && queue.peakDepth() == 2);
    int value = 0;
    require(queue.tryPop(value) && value == 1);
    producer.join();
    require(queue.tryPop(value) && value == 2);
    require(queue.tryPop(value) && value == 3);
    require(!queue.tryPop(value));
    require(queue.peakDepth() == 2 && queue.blockedPushes() == 1);
    std::cout << "PASS: queue-full push blocks; all three frames drain in order; "
                 "peak depth = 2; blocked pushes = 1\n";
}
