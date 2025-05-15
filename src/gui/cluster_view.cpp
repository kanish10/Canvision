#include "cluster_view.h"
#include "analysis/feature_extractor.h"

#include <QPainter>
#include <QPaintEvent>
#include <QFont>
#include <algorithm>
#include <cstdio>
#include <limits>

ClusterView::ClusterView(QWidget* parent)
    : QWidget(parent)
{
    setMinimumSize(300, 200);
    setAttribute(Qt::WA_OpaquePaintEvent);
}

void ClusterView::refresh(const std::vector<CANSignalState>& snapshot) {
    snapshot_ = snapshot;
    update();
}

void ClusterView::updateClusters(const std::vector<CANSignalState>& snapshot) {
    snapshot_ = snapshot;
    update();
}

QColor ClusterView::clusterColor(int cluster) {
    switch (cluster) {
        case 0:  return QColor(0xFF, 0x60, 0x60);
        case 1:  return QColor(0x60, 0x60, 0xFF);
        case 2:  return QColor(0x60, 0xFF, 0x60);
        case 3:  return QColor(0xFF, 0xAA, 0x30);
        default: return QColor(0xAA, 0xAA, 0xAA);
    }
}

void ClusterView::paintEvent(QPaintEvent* /*event*/) {
    QPainter painter(this);
    painter.setRenderHint(QPainter::Antialiasing);

    const QColor BG_COLOR(0x1E, 0x1E, 0x2E);
    const QColor GRID_COLOR(0x40, 0x40, 0x55);
    const QColor AXIS_COLOR(0xCC, 0xCC, 0xCC);
    const QColor TEXT_COLOR(0xFF, 0xFF, 0xFF);

    const int W = width();
    const int H = height();

    painter.fillRect(rect(), BG_COLOR);

    const int ML = 60, MR = 120, MT = 35, MB = 35;
    const int PW = W - ML - MR;
    const int PH = H - MT - MB;

    if (PW <= 0 || PH <= 0) return;

    // Title
    painter.setPen(AXIS_COLOR);
    QFont title_font = painter.font();
    title_font.setPointSize(10);
    title_font.setBold(true);
    painter.setFont(title_font);
    painter.drawText(ML, MT - 8, "Cluster View: Frequency vs Entropy");

    if (snapshot_.empty()) {
        painter.drawText(ML + PW / 2 - 60, MT + PH / 2, "No data available");
        return;
    }

    // Extract features
    auto features = FeatureExtractor::extractAll(snapshot_);
    if (features.empty()) {
        painter.setPen(AXIS_COLOR);
        painter.drawText(ML + 10, MT + PH / 2, "Collecting data...");
        return;
    }

    // Determine axis ranges
    double freq_min = 0.0, freq_max = 1.0;
    double entr_min = 0.0, entr_max = 1.0;

    for (const auto& fv : features) {
        freq_max = std::max(freq_max, fv.frequency);
        entr_max = std::max(entr_max, fv.entropy);
    }
    freq_max *= 1.1;
    entr_max = std::max(entr_max * 1.1, 1.0);

    auto mapX = [&](double f) -> int {
        return ML + static_cast<int>((f - freq_min) / (freq_max - freq_min) * PW);
    };
    auto mapY = [&](double e) -> int {
        return MT + PH - static_cast<int>((e - entr_min) / (entr_max - entr_min) * PH);
    };

    // Draw grid
    painter.setPen(QPen(GRID_COLOR, 1, Qt::DashLine));
    for (int i = 0; i <= 5; i++) {
        int x = ML + i * PW / 5;
        int y = MT + i * PH / 5;
        painter.drawLine(x, MT, x, MT + PH);
        painter.drawLine(ML, y, ML + PW, y);
    }

    // Axes
    painter.setPen(QPen(AXIS_COLOR, 1));
    painter.drawLine(ML, MT, ML, MT + PH);
    painter.drawLine(ML, MT + PH, ML + PW, MT + PH);

    // Axis labels
    QFont lbl_font = painter.font();
    lbl_font.setPointSize(8);
    lbl_font.setBold(false);
    painter.setFont(lbl_font);
    painter.setPen(AXIS_COLOR);

    for (int i = 0; i <= 5; i++) {
        double f = freq_min + (freq_max - freq_min) * i / 5.0;
        int x = ML + i * PW / 5;
        char buf[16];
        snprintf(buf, sizeof(buf), "%.0f", f);
        painter.drawText(x - 12, MT + PH + 16, QString(buf));

        double e = entr_min + (entr_max - entr_min) * i / 5.0;
        int y = MT + PH - i * PH / 5;
        snprintf(buf, sizeof(buf), "%.1f", e);
        painter.drawText(2, y + 4, QString(buf));
    }

    // X-axis label
    painter.drawText(ML + PW / 2 - 30, MT + PH + 28, "Frequency (Hz)");

    // Y-axis label (rotated)
    painter.save();
    painter.translate(12, MT + PH / 2);
    painter.rotate(-90);
    painter.drawText(-30, 0, "Entropy (bits)");
    painter.restore();

    // Draw points
    const int POINT_RADIUS = 8;
    for (const auto& fv : features) {
        int px = mapX(fv.frequency);
        int py = mapY(fv.entropy);

        // Find cluster assignment from snapshot
        int cluster = -1;
        for (const auto& state : snapshot_) {
            if (state.id == fv.can_id) {
                cluster = state.cluster_assignment;
                break;
            }
        }

        QColor fill = clusterColor(cluster);
        painter.setPen(QPen(Qt::white, 1));
        painter.setBrush(QBrush(fill));
        painter.drawEllipse(px - POINT_RADIUS, py - POINT_RADIUS,
                            POINT_RADIUS * 2, POINT_RADIUS * 2);

        // Label
        char id_buf[10];
        snprintf(id_buf, sizeof(id_buf), "0x%03X", fv.can_id);
        painter.setPen(TEXT_COLOR);
        QFont id_font = painter.font();
        id_font.setPointSize(7);
        painter.setFont(id_font);
        painter.drawText(px + POINT_RADIUS + 2, py + 4, QString(id_buf));
    }

    // Legend
    painter.setPen(AXIS_COLOR);
    QFont leg_font = painter.font();
    leg_font.setPointSize(8);
    painter.setFont(leg_font);

    const char* cluster_labels[] = { "Cluster 0", "Cluster 1", "Cluster 2", "Cluster 3", "Unassigned" };
    int legend_x = ML + PW + 8;
    int legend_y = MT + 10;
    for (int c = 0; c < 5; c++) {
        QColor fill = (c < 4) ? clusterColor(c) : clusterColor(-1);
        painter.setBrush(QBrush(fill));
        painter.setPen(QPen(Qt::white, 1));
        painter.drawRect(legend_x, legend_y + c * 18, 12, 12);
        painter.setPen(AXIS_COLOR);
        painter.drawText(legend_x + 16, legend_y + c * 18 + 10, cluster_labels[c]);
    }
}
