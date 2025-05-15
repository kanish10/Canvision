#include "signal_plot.h"

#include <QPainter>
#include <QPaintEvent>
#include <QFont>
#include <algorithm>
#include <cstdio>
#include <limits>

SignalPlot::SignalPlot(QWidget* parent)
    : QWidget(parent)
{
    setMinimumSize(300, 200);
    setAttribute(Qt::WA_OpaquePaintEvent);
}

void SignalPlot::setSignalId(uint32_t can_id) {
    selected_id_ = can_id;
    history_.clear();
    has_signal_   = false;
    update();
}

void SignalPlot::setDecoded(bool decoded) {
    decoded_ = decoded;
    update();
}

void SignalPlot::refresh(const std::vector<CANSignalState>& snapshot) {
    for (const auto& state : snapshot) {
        if (state.id == selected_id_) {
            history_    = state.history;
            label_      = state.user_label;
            has_signal_ = true;
            break;
        }
    }
    update();
}

void SignalPlot::paintEvent(QPaintEvent* /*event*/) {
    QPainter painter(this);
    painter.setRenderHint(QPainter::Antialiasing);

    const QColor BG_COLOR(0x1E, 0x1E, 0x2E);
    const QColor GRID_COLOR(0x40, 0x40, 0x55);
    const QColor AXIS_COLOR(0xCC, 0xCC, 0xCC);
    const QColor PLOT_COLOR(0x00, 0xFF, 0xFF);    // cyan for byte 0
    const QColor PLOT_COLOR2(0xFF, 0x00, 0xFF);   // magenta for byte 1

    const int W = width();
    const int H = height();

    // Background
    painter.fillRect(rect(), BG_COLOR);

    const int MARGIN_LEFT   = 55;
    const int MARGIN_RIGHT  = 15;
    const int MARGIN_TOP    = 35;
    const int MARGIN_BOTTOM = 30;

    const int plot_w = W - MARGIN_LEFT - MARGIN_RIGHT;
    const int plot_h = H - MARGIN_TOP  - MARGIN_BOTTOM;

    if (plot_w <= 0 || plot_h <= 0) return;

    // Title
    painter.setPen(AXIS_COLOR);
    QFont title_font = painter.font();
    title_font.setPointSize(10);
    title_font.setBold(true);
    painter.setFont(title_font);

    if (selected_id_ == 0) {
        painter.drawText(MARGIN_LEFT, MARGIN_TOP - 5,
            "Select a row in the table to view signal");
        return;
    }

    char title_buf[64];
    snprintf(title_buf, sizeof(title_buf), "Signal 0x%03X", selected_id_);
    QString title = QString(title_buf);
    if (!label_.empty()) {
        title += QString(" — ") + QString::fromStdString(label_);
    }
    title += decoded_ ? "  [16-bit]" : "  [Byte 0]";
    painter.drawText(MARGIN_LEFT, MARGIN_TOP - 8, title);

    if (history_.empty()) {
        painter.setPen(AXIS_COLOR);
        painter.drawText(MARGIN_LEFT + plot_w / 2 - 50, MARGIN_TOP + plot_h / 2,
            "No data yet...");
        return;
    }

    // Determine time window
    double t_end   = history_.back().first;
    double t_start = t_end - WINDOW_SECS;

    // Extract (time, value) pairs in window
    struct Point { double t, v; };
    std::vector<Point> pts0, pts1;

    for (const auto& [ts, data] : history_) {
        if (ts < t_start) continue;

        double v0 = data.empty() ? 0.0 : static_cast<double>(data[0]);
        double v1 = (data.size() >= 2) ? static_cast<double>(data[1]) : 0.0;

        if (decoded_ && data.size() >= 2) {
            // Big-endian uint16
            uint16_t raw = (static_cast<uint16_t>(data[0]) << 8) | data[1];
            v0 = static_cast<double>(raw);
            pts0.push_back({ ts, v0 });
        } else {
            pts0.push_back({ ts, v0 });
            if (data.size() >= 2 && !decoded_) {
                pts1.push_back({ ts, v1 });
            }
        }
    }

    if (pts0.empty()) return;

    // Auto-scale Y axis
    double y_min = std::numeric_limits<double>::max();
    double y_max = std::numeric_limits<double>::lowest();
    for (auto& p : pts0) { y_min = std::min(y_min, p.v); y_max = std::max(y_max, p.v); }
    for (auto& p : pts1) { y_min = std::min(y_min, p.v); y_max = std::max(y_max, p.v); }

    if (y_max - y_min < 1.0) {
        y_min -= 1.0;
        y_max += 1.0;
    } else {
        double pad = (y_max - y_min) * 0.05;
        y_min -= pad;
        y_max += pad;
    }

    auto mapX = [&](double t) -> double {
        return MARGIN_LEFT + (t - t_start) / WINDOW_SECS * plot_w;
    };
    auto mapY = [&](double v) -> double {
        return MARGIN_TOP + plot_h - (v - y_min) / (y_max - y_min) * plot_h;
    };

    // Draw grid
    painter.setPen(QPen(GRID_COLOR, 1, Qt::DashLine));
    const int NUM_X_GRID = 5;
    const int NUM_Y_GRID = 4;
    for (int i = 0; i <= NUM_X_GRID; i++) {
        double t = t_start + WINDOW_SECS * i / NUM_X_GRID;
        int x = static_cast<int>(mapX(t));
        painter.drawLine(x, MARGIN_TOP, x, MARGIN_TOP + plot_h);
    }
    for (int i = 0; i <= NUM_Y_GRID; i++) {
        double v = y_min + (y_max - y_min) * i / NUM_Y_GRID;
        int y = static_cast<int>(mapY(v));
        painter.drawLine(MARGIN_LEFT, y, MARGIN_LEFT + plot_w, y);
    }

    // Draw axes
    painter.setPen(QPen(AXIS_COLOR, 1));
    painter.drawLine(MARGIN_LEFT, MARGIN_TOP, MARGIN_LEFT, MARGIN_TOP + plot_h);
    painter.drawLine(MARGIN_LEFT, MARGIN_TOP + plot_h, MARGIN_LEFT + plot_w, MARGIN_TOP + plot_h);

    // Axis labels
    QFont label_font = painter.font();
    label_font.setPointSize(7);
    label_font.setBold(false);
    painter.setFont(label_font);
    painter.setPen(AXIS_COLOR);

    for (int i = 0; i <= NUM_X_GRID; i++) {
        double t = t_start + WINDOW_SECS * i / NUM_X_GRID;
        int x = static_cast<int>(mapX(t));
        char buf[12];
        snprintf(buf, sizeof(buf), "%.1fs", t < 0 ? 0.0 : t);
        painter.drawText(x - 12, MARGIN_TOP + plot_h + 14, QString(buf));
    }
    for (int i = 0; i <= NUM_Y_GRID; i++) {
        double v = y_min + (y_max - y_min) * i / NUM_Y_GRID;
        int y = static_cast<int>(mapY(v));
        char buf[16];
        snprintf(buf, sizeof(buf), "%.0f", v);
        painter.drawText(2, y + 4, QString(buf));
    }

    // Draw plot line for byte 0 (cyan)
    if (pts0.size() >= 2) {
        painter.setPen(QPen(PLOT_COLOR, 2));
        for (size_t i = 1; i < pts0.size(); i++) {
            painter.drawLine(
                static_cast<int>(mapX(pts0[i-1].t)), static_cast<int>(mapY(pts0[i-1].v)),
                static_cast<int>(mapX(pts0[i].t)),   static_cast<int>(mapY(pts0[i].v))
            );
        }
    }

    // Draw plot line for byte 1 (magenta) in raw mode
    if (!decoded_ && pts1.size() >= 2) {
        painter.setPen(QPen(PLOT_COLOR2, 2));
        for (size_t i = 1; i < pts1.size(); i++) {
            painter.drawLine(
                static_cast<int>(mapX(pts1[i-1].t)), static_cast<int>(mapY(pts1[i-1].v)),
                static_cast<int>(mapX(pts1[i].t)),   static_cast<int>(mapY(pts1[i].v))
            );
        }
    }
}
