#include "feature_extractor.h"

#include <cmath>
#include <array>
#include <numeric>
#include <algorithm>
#include <functional>

FeatureVector FeatureExtractor::extract(const CANSignalState& state) {
    FeatureVector fv;
    fv.can_id    = state.id;
    fv.frequency = state.frequency;

    if (state.history.empty()) {
        return fv;
    }

    // Collect all bytes and byte0 values across history
    std::vector<double> all_bytes;
    std::vector<double> byte0_vals;
    all_bytes.reserve(state.history.size() * 8);
    byte0_vals.reserve(state.history.size());

    // For entropy: count occurrences of each byte value
    std::array<uint64_t, 256> byte_counts{};
    byte_counts.fill(0);
    uint64_t total_bytes = 0;

    // For change rate
    uint64_t changes = 0;

    for (size_t i = 0; i < state.history.size(); i++) {
        const auto& data = state.history[i].second;

        for (size_t b = 0; b < data.size(); b++) {
            uint8_t byte_val = data[b];
            all_bytes.push_back(static_cast<double>(byte_val));
            byte_counts[byte_val]++;
            total_bytes++;
        }

        if (!data.empty()) {
            byte0_vals.push_back(static_cast<double>(data[0]));
        }

        // Check if this frame differs from the previous one
        if (i > 0) {
            const auto& prev = state.history[i - 1].second;
            if (data != prev) {
                changes++;
            }
        }
    }

    // Compute mean and variance for all bytes
    if (!all_bytes.empty()) {
        double sum = std::accumulate(all_bytes.begin(), all_bytes.end(), 0.0);
        fv.byte_mean = sum / static_cast<double>(all_bytes.size());

        double var_sum = 0.0;
        for (double v : all_bytes) {
            double diff = v - fv.byte_mean;
            var_sum += diff * diff;
        }
        fv.byte_variance = var_sum / static_cast<double>(all_bytes.size());
    }

    // Compute mean and variance for byte 0
    if (!byte0_vals.empty()) {
        double sum = std::accumulate(byte0_vals.begin(), byte0_vals.end(), 0.0);
        fv.byte0_mean = sum / static_cast<double>(byte0_vals.size());

        double var_sum = 0.0;
        for (double v : byte0_vals) {
            double diff = v - fv.byte0_mean;
            var_sum += diff * diff;
        }
        fv.byte0_variance = var_sum / static_cast<double>(byte0_vals.size());
    }

    // Shannon entropy: -Σ p·log2(p)
    if (total_bytes > 0) {
        double entropy = 0.0;
        for (uint64_t count : byte_counts) {
            if (count > 0) {
                double p = static_cast<double>(count) / static_cast<double>(total_bytes);
                entropy -= p * std::log2(p);
            }
        }
        fv.entropy = entropy;
    }

    // Change rate: fraction of frames where data changed
    if (state.history.size() > 1) {
        fv.change_rate = static_cast<double>(changes) / static_cast<double>(state.history.size() - 1);
    }

    return fv;
}

std::vector<FeatureVector> FeatureExtractor::extractAll(const std::vector<CANSignalState>& states) {
    std::vector<FeatureVector> result;
    result.reserve(states.size());
    for (const auto& state : states) {
        if (state.history.size() >= 5) { // need enough history
            result.push_back(extract(state));
        }
    }
    return result;
}

void FeatureExtractor::normalize(std::vector<FeatureVector>& features) {
    if (features.size() < 2) return;

    // Feature accessor lambdas for each dimension
    using Accessor = std::function<double&(FeatureVector&)>;
    std::vector<Accessor> accessors = {
        [](FeatureVector& f) -> double& { return f.frequency; },
        [](FeatureVector& f) -> double& { return f.byte_mean; },
        [](FeatureVector& f) -> double& { return f.byte_variance; },
        [](FeatureVector& f) -> double& { return f.entropy; },
        [](FeatureVector& f) -> double& { return f.change_rate; },
        [](FeatureVector& f) -> double& { return f.byte0_mean; },
        [](FeatureVector& f) -> double& { return f.byte0_variance; },
    };

    for (auto& accessor : accessors) {
        double sum = 0.0;
        for (auto& fv : features) sum += accessor(fv);
        double mean = sum / static_cast<double>(features.size());

        double var_sum = 0.0;
        for (auto& fv : features) {
            double diff = accessor(fv) - mean;
            var_sum += diff * diff;
        }
        double stddev = std::sqrt(var_sum / static_cast<double>(features.size()));
        if (stddev < 1e-10) continue; // avoid divide-by-zero

        for (auto& fv : features) {
            accessor(fv) = (accessor(fv) - mean) / stddev;
        }
    }
}
