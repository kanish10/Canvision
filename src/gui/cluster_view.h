#ifndef CLUSTER_VIEW_H
#define CLUSTER_VIEW_H

#include "core/signal_database.h"
#include "analysis/feature_extractor.h"

#include <QWidget>
#include <vector>

// 2D scatter plot of CAN signals colored by cluster assignment.
// X axis = frequency (Hz), Y axis = entropy (bits).
class ClusterView : public QWidget {
    Q_OBJECT

public:
    explicit ClusterView(QWidget* parent = nullptr);

    // Update with the latest snapshot (called from main timer)
    void refresh(const std::vector<CANSignalState>& snapshot);

    // Update displayed cluster assignments from external run
    void updateClusters(const std::vector<CANSignalState>& snapshot);

signals:
    // Emitted when user requests clustering with k clusters
    void clusterRequested(int k);

protected:
    void paintEvent(QPaintEvent* event) override;

private:
    std::vector<CANSignalState> snapshot_;

    // Returns the cluster background/fill color
    static QColor clusterColor(int cluster);
};

#endif // CLUSTER_VIEW_H
