#ifndef SIGNAL_PLOT_H
#define SIGNAL_PLOT_H

#include "core/signal_database.h"

#include <QWidget>
#include <cstdint>
#include <vector>

// Real-time signal waveform plot widget.
// Draws time-series data for a selected CAN ID using QPainter.
class SignalPlot : public QWidget {
    Q_OBJECT

public:
    explicit SignalPlot(QWidget* parent = nullptr);

    // Update the plot with the latest database snapshot
    void refresh(const std::vector<CANSignalState>& snapshot);

public slots:
    // Select which CAN ID to display
    void setSignalId(uint32_t can_id);

    // Toggle between raw byte 0 and 16-bit decoded view
    void setDecoded(bool decoded);

protected:
    void paintEvent(QPaintEvent* event) override;

private:
    uint32_t selected_id_{ 0 };
    bool     decoded_{ false };
    bool     has_signal_{ false };

    // Cached copy of history for the selected signal
    std::deque<std::pair<double, std::vector<uint8_t>>> history_;
    std::string label_;

    static constexpr double WINDOW_SECS = 5.0; // show last N seconds
};

#endif // SIGNAL_PLOT_H
