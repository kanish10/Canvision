#ifndef MESSAGE_TABLE_H
#define MESSAGE_TABLE_H

#include "core/signal_database.h"

#include <QTableWidget>
#include <QTimer>
#include <vector>
#include <unordered_map>
#include <unordered_set>

// Live CAN message table widget.
// Columns: ID, Data (hex), DLC, Count, Freq(Hz), Label, Cluster
// Double-clicking the Label column opens a rename dialog.
// Rows are color-coded by cluster assignment.
class MessageTable : public QTableWidget {
    Q_OBJECT

public:
    explicit MessageTable(QWidget* parent = nullptr);

    // Refresh table contents from a signal database snapshot
    void refresh(const std::vector<CANSignalState>& snapshot);

signals:
    // Emitted when the user clicks a row — passes the CAN ID
    void signalSelected(uint32_t can_id);

    // Emitted when the user renames a label
    void labelChanged(uint32_t can_id, const QString& new_label);

private slots:
    void onCellDoubleClicked(int row, int col);
    void onCellClicked(int row, int col);
    void clearHighlight();

private:
    enum Column {
        COL_ID = 0,
        COL_DATA,
        COL_DLC,
        COL_COUNT,
        COL_FREQ,
        COL_LABEL,
        COL_CLUSTER,
        COL_COUNT_TOTAL
    };

    // Map CAN ID → row index for fast updates
    std::unordered_map<uint32_t, int> id_to_row_;

    // Previously seen data per ID for change detection
    std::unordered_map<uint32_t, std::vector<uint8_t>> prev_data_;

    // Rows that are currently highlighted yellow (to revert)
    std::unordered_set<int> highlighted_rows_;

    QTimer* highlight_timer_;

    // Returns background color for a cluster assignment
    static QColor clusterColor(int cluster);
};

#endif // MESSAGE_TABLE_H
