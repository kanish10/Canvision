#ifndef THREAD_SAFE_QUEUE_H
#define THREAD_SAFE_QUEUE_H

#include <queue>
#include <cstddef>
#include <pthread.h>

// Thread-safe FIFO queue using POSIX pthreads mutex and condition variable.
// Intentionally uses pthread primitives (not std::mutex) per project spec.
template<typename T>
class ThreadSafeQueue {
public:
    explicit ThreadSafeQueue(size_t max_size = 10000)
        : max_size_(max_size)
    {
        pthread_mutex_init(&mutex_, nullptr);
        pthread_cond_init(&cond_not_empty_, nullptr);
        pthread_cond_init(&cond_not_full_, nullptr);
    }

    ~ThreadSafeQueue() {
        pthread_mutex_destroy(&mutex_);
        pthread_cond_destroy(&cond_not_empty_);
        pthread_cond_destroy(&cond_not_full_);
    }

    // Push an item. Blocks if the queue is full until space is available.
    void push(const T& item) {
        pthread_mutex_lock(&mutex_);
        while (queue_.size() >= max_size_) {
            pthread_cond_wait(&cond_not_full_, &mutex_);
        }
        queue_.push(item);
        pthread_cond_signal(&cond_not_empty_);
        pthread_mutex_unlock(&mutex_);
    }

    // Try to pop an item. Returns false immediately if queue is empty.
    bool tryPop(T& item) {
        pthread_mutex_lock(&mutex_);
        if (queue_.empty()) {
            pthread_mutex_unlock(&mutex_);
            return false;
        }
        item = queue_.front();
        queue_.pop();
        pthread_cond_signal(&cond_not_full_);
        pthread_mutex_unlock(&mutex_);
        return true;
    }

    // Block until an item is available, then pop it.
    void waitPop(T& item) {
        pthread_mutex_lock(&mutex_);
        while (queue_.empty()) {
            pthread_cond_wait(&cond_not_empty_, &mutex_);
        }
        item = queue_.front();
        queue_.pop();
        pthread_cond_signal(&cond_not_full_);
        pthread_mutex_unlock(&mutex_);
    }

    // Returns the current number of items in the queue.
    size_t size() const {
        pthread_mutex_lock(&mutex_);
        size_t s = queue_.size();
        pthread_mutex_unlock(&mutex_);
        return s;
    }

    // Remove all items from the queue.
    void clear() {
        pthread_mutex_lock(&mutex_);
        while (!queue_.empty()) queue_.pop();
        pthread_cond_broadcast(&cond_not_full_);
        pthread_mutex_unlock(&mutex_);
    }

    // Returns true if the queue has no items.
    bool empty() const {
        pthread_mutex_lock(&mutex_);
        bool e = queue_.empty();
        pthread_mutex_unlock(&mutex_);
        return e;
    }

private:
    std::queue<T>      queue_;
    mutable pthread_mutex_t mutex_;
    pthread_cond_t     cond_not_empty_;
    pthread_cond_t     cond_not_full_;
    size_t             max_size_;
};

#endif // THREAD_SAFE_QUEUE_H
