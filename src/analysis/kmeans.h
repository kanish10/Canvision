#ifndef KMEANS_H
#define KMEANS_H

#include "feature_extractor.h"
#include <vector>

// K-means clustering implemented from scratch using Lloyd's algorithm
// with k-means++ initialization.
class KMeans {
public:
    struct Result {
        std::vector<int>               assignments;  // cluster index per input feature vector
        std::vector<std::vector<double>> centroids;  // final centroid positions
        int    iterations{ 0 };
        double total_distance{ 0.0 };
    };

    // Run k-means clustering on the given feature vectors.
    // k: number of clusters (default 4)
    // max_iterations: Lloyd's algorithm iteration limit
    // seed: random seed for reproducibility
    static Result cluster(
        const std::vector<FeatureVector>& features,
        int k             = 4,
        int max_iterations = 100,
        int seed           = 42
    );

private:
    // Convert a FeatureVector to a numeric vector for distance calculations
    static std::vector<double> featureToVector(const FeatureVector& fv);

    // Euclidean distance between two feature vectors
    static double euclideanDistance(const std::vector<double>& a, const std::vector<double>& b);
};

#endif // KMEANS_H
