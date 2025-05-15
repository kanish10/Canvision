#ifndef FEATURE_EXTRACTOR_H
#define FEATURE_EXTRACTOR_H

#include "core/signal_database.h"
#include <vector>
#include <cstdint>

// Feature vector computed from a CAN signal's history
struct FeatureVector {
    uint32_t can_id{ 0 };
    double frequency{ 0.0 };      // messages per second
    double byte_mean{ 0.0 };      // mean of all data bytes across history
    double byte_variance{ 0.0 };  // variance of data bytes across history
    double entropy{ 0.0 };        // Shannon entropy of byte value distribution (bits, 0–8)
    double change_rate{ 0.0 };    // fraction of consecutive frames where any byte changed
    double byte0_mean{ 0.0 };     // mean of byte 0 specifically
    double byte0_variance{ 0.0 }; // variance of byte 0 specifically
};

// Computes feature vectors from CAN signal histories.
class FeatureExtractor {
public:
    // Extract a single feature vector from one signal state
    static FeatureVector extract(const CANSignalState& state);

    // Extract feature vectors for all signals
    static std::vector<FeatureVector> extractAll(const std::vector<CANSignalState>& states);

    // Z-score normalize all features in-place (zero mean, unit variance per feature)
    static void normalize(std::vector<FeatureVector>& features);
};

#endif // FEATURE_EXTRACTOR_H
