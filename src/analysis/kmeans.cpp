#include "kmeans.h"

#include <cmath>
#include <limits>
#include <random>
#include <algorithm>
#include <numeric>

std::vector<double> KMeans::featureToVector(const FeatureVector& fv) {
    return {
        fv.frequency,
        fv.byte_mean,
        fv.byte_variance,
        fv.entropy,
        fv.change_rate,
        fv.byte0_mean,
        fv.byte0_variance,
    };
}

double KMeans::euclideanDistance(const std::vector<double>& a, const std::vector<double>& b) {
    double sum = 0.0;
    size_t n   = std::min(a.size(), b.size());
    for (size_t i = 0; i < n; i++) {
        double diff = a[i] - b[i];
        sum += diff * diff;
    }
    return std::sqrt(sum);
}

KMeans::Result KMeans::cluster(
    const std::vector<FeatureVector>& features,
    int k,
    int max_iterations,
    int seed)
{
    Result result;

    if (features.empty() || k <= 0) return result;
    if (k > static_cast<int>(features.size())) {
        k = static_cast<int>(features.size());
    }

    // Convert all features to vectors
    std::vector<std::vector<double>> pts;
    pts.reserve(features.size());
    for (const auto& fv : features) {
        pts.push_back(featureToVector(fv));
    }

    int n = static_cast<int>(pts.size());
    int dims = static_cast<int>(pts[0].size());

    std::mt19937 rng(static_cast<unsigned>(seed));

    // ── k-means++ initialization ──────────────────────────────────────────
    std::vector<std::vector<double>> centroids;
    centroids.reserve(k);

    // Pick first centroid uniformly at random
    {
        std::uniform_int_distribution<int> pick(0, n - 1);
        centroids.push_back(pts[pick(rng)]);
    }

    // Pick remaining centroids with probability proportional to squared distance
    for (int c = 1; c < k; c++) {
        std::vector<double> dist_sq(n);
        for (int i = 0; i < n; i++) {
            double min_d = std::numeric_limits<double>::max();
            for (const auto& centroid : centroids) {
                double d = euclideanDistance(pts[i], centroid);
                min_d    = std::min(min_d, d * d);
            }
            dist_sq[i] = min_d;
        }

        double total = std::accumulate(dist_sq.begin(), dist_sq.end(), 0.0);
        std::uniform_real_distribution<double> uni(0.0, total);
        double target = uni(rng);

        double cumulative = 0.0;
        int chosen = n - 1;
        for (int i = 0; i < n; i++) {
            cumulative += dist_sq[i];
            if (cumulative >= target) {
                chosen = i;
                break;
            }
        }
        centroids.push_back(pts[chosen]);
    }

    // ── Lloyd's algorithm ─────────────────────────────────────────────────
    std::vector<int> assignments(n, -1);

    for (int iter = 0; iter < max_iterations; iter++) {
        bool changed = false;

        // Assignment step
        for (int i = 0; i < n; i++) {
            double best_dist = std::numeric_limits<double>::max();
            int    best_c    = 0;
            for (int c = 0; c < k; c++) {
                double d = euclideanDistance(pts[i], centroids[c]);
                if (d < best_dist) {
                    best_dist = d;
                    best_c    = c;
                }
            }
            if (assignments[i] != best_c) {
                assignments[i] = best_c;
                changed        = true;
            }
        }

        if (!changed) {
            result.iterations = iter + 1;
            break;
        }

        // Update step: recompute centroids as mean of assigned points
        std::vector<std::vector<double>> new_centroids(k, std::vector<double>(dims, 0.0));
        std::vector<int> counts(k, 0);

        for (int i = 0; i < n; i++) {
            int c = assignments[i];
            counts[c]++;
            for (int d = 0; d < dims; d++) {
                new_centroids[c][d] += pts[i][d];
            }
        }

        for (int c = 0; c < k; c++) {
            if (counts[c] > 0) {
                for (int d = 0; d < dims; d++) {
                    new_centroids[c][d] /= static_cast<double>(counts[c]);
                }
                centroids[c] = new_centroids[c];
            }
            // If a cluster is empty, keep its centroid (degenerate case)
        }

        result.iterations = iter + 1;
    }

    // Compute total distance
    double total_d = 0.0;
    for (int i = 0; i < n; i++) {
        total_d += euclideanDistance(pts[i], centroids[assignments[i]]);
    }

    result.assignments    = assignments;
    result.centroids      = centroids;
    result.total_distance = total_d;
    return result;
}
