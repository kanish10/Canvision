#include "message_table.h"

#include <QHeaderView>
#include <QInputDialog>
#include <QColor>
#include <QBrush>

#include <cstdio>
#include <algorithm>

static QString hexBytes(const std::vector<uint8_t>& data) {
    QString s;
    for (size_t i = 0; i < data.size(); i++) {
        if (i > 0) s += ' ';
        char buf[4];
        snprintf(buf, sizeof(buf), "%02X", data[i]);
        s += buf;
    }
    return s;
}

QColor MessageTable::clusterColor(int cluster) {
    switch (cluster) {
        case 0:  return QColor(0xFF, 0xE0, 0xE0); // light red
        case 1:  return QColor(0xE0, 0xE0, 0xFF); // light blue
        case 2:  return QColor(0xE0, 0xFF, 0xE0); // light green
        case 3:  return QColor(0xFF, 0xE8, 0xCC); // light orange
        default: return QColor(0xFF, 0xFF, 0xFF); // white (unassigned)
    }
}

MessageTable::MessageTable(QWidget* parent)
    : QTableWidget(parent)
{
    setColumnCount(COL_COUNT_TOTAL);
    setHorizontalHeaderLabels({ "ID", "Data", "DLC", "Count", "Freq (Hz)", "Label", "Cluster" });

    horizontalHeader()->setSectionResizeMode(COL_DATA, QHeaderView::Stretch);
    horizontalHeader()->setSectionResizeMode(COL_ID, QHeaderView::ResizeToContents);
    horizontalHeader()->setSectionResizeMode(COL_DLC, QHeaderView::ResizeToContents);
    horizontalHeader()->setSectionResizeMode(COL_COUNT, QHeaderView::ResizeToContents);
    horizontalHeader()->setSectionResizeMode(COL_FREQ, QHeaderView::ResizeToContents);
    horizontalHeader()->setSectionResizeMode(COL_LABEL, QHeaderView::ResizeToContents);
    horizontalHeader()->setSectionResizeMode(COL_CLUSTER, QHeaderView::ResizeToContents);

    verticalHeader()->setVisible(false);
    setSelectionBehavior(QAbstractItemView::SelectRows);
    setEditTriggers(QAbstractItemView::NoEditTriggers);
    setSortingEnabled(true);
    setAlternatingRowColors(false);

    highlight_timer_ = new QTimer(this);
    highlight_timer_->setSingleShot(true);
    highlight_timer_->setInterval(200);
    connect(highlight_timer_, &QTimer::timeout, this, &MessageTable::clearHighlight);

    connect(this, &QTableWidget::cellDoubleClicked, this, &MessageTable::onCellDoubleClicked);
    connect(this, &QTableWidget::cellClicked, this, &MessageTable::onCellClicked);
}

void MessageTable::refresh(const std::vector<CANSignalState>& snapshot) {
    // Temporarily disable sorting so row indices stay stable during update
    setSortingEnabled(false);

    for (const auto& state : snapshot) {
        uint32_t id = state.id;

        // Determine if this is a new row
        bool is_new = (id_to_row_.find(id) == id_to_row_.end());
        int  row;

        if (is_new) {
            row = rowCount();
            insertRow(row);
            id_to_row_[id] = row;

            // Populate static-ish fields
            char id_buf[10];
            snprintf(id_buf, sizeof(id_buf), "0x%03X", id);
            auto* id_item = new QTableWidgetItem(QString(id_buf));
            id_item->setData(Qt::UserRole, static_cast<uint>(id)); // store raw ID
            setItem(row, COL_ID, id_item);

            setItem(row, COL_DATA,    new QTableWidgetItem());
            setItem(row, COL_DLC,     new QTableWidgetItem());
            setItem(row, COL_COUNT,   new QTableWidgetItem());
            setItem(row, COL_FREQ,    new QTableWidgetItem());
            setItem(row, COL_LABEL,   new QTableWidgetItem());
            setItem(row, COL_CLUSTER, new QTableWidgetItem());
        } else {
            row = id_to_row_[id];
        }

        // Check for data change
        bool data_changed = false;
        auto it = prev_data_.find(id);
        if (it != prev_data_.end()) {
            data_changed = (it->second != state.last_data);
        }
        prev_data_[id] = state.last_data;

        // Update data fields
        item(row, COL_DATA)->setText(hexBytes(state.last_data));
        item(row, COL_DLC)->setText(QString::number(
            static_cast<int>(state.last_data.size())));
        item(row, COL_COUNT)->setText(QString::number(state.message_count));

        char freq_buf[16];
        snprintf(freq_buf, sizeof(freq_buf), "%.1f", state.frequency);
        item(row, COL_FREQ)->setText(QString(freq_buf));

        item(row, COL_LABEL)->setText(QString::fromStdString(state.user_label));

        QString cluster_str = (state.cluster_assignment >= 0)
            ? QString::number(state.cluster_assignment)
            : "-";
        item(row, COL_CLUSTER)->setText(cluster_str);

        // Apply cluster background color
        QColor bg = data_changed ? QColor(0xFF, 0xFF, 0x00) : clusterColor(state.cluster_assignment);
        for (int col = 0; col < COL_COUNT_TOTAL; col++) {
            if (item(row, col)) {
                item(row, col)->setBackground(QBrush(bg));
            }
        }

        if (data_changed) {
            highlighted_rows_.insert(row);
            if (!highlight_timer_->isActive()) {
                highlight_timer_->start();
            }
        }
    }

    setSortingEnabled(true);
}

void MessageTable::onCellDoubleClicked(int row, int col) {
    if (col != COL_LABEL) return;

    auto* id_item = item(row, COL_ID);
    if (!id_item) return;
    uint32_t can_id = static_cast<uint32_t>(id_item->data(Qt::UserRole).toUInt());

    QString current = item(row, COL_LABEL)->text();
    bool ok = false;
    QString new_label = QInputDialog::getText(
        this,
        "Rename Signal",
        QString("Label for 0x%1:").arg(can_id, 3, 16, QChar('0')).toUpper(),
        QLineEdit::Normal,
        current,
        &ok
    );

    if (ok) {
        item(row, COL_LABEL)->setText(new_label);
        emit labelChanged(can_id, new_label);
    }
}

void MessageTable::onCellClicked(int row, int /*col*/) {
    auto* id_item = item(row, COL_ID);
    if (!id_item) return;
    uint32_t can_id = static_cast<uint32_t>(id_item->data(Qt::UserRole).toUInt());
    emit signalSelected(can_id);
}

void MessageTable::clearHighlight() {
    for (int row : highlighted_rows_) {
        // Re-apply cluster color (need to find the ID for this row)
        auto* id_item = item(row, COL_ID);
        if (!id_item) continue;
        uint32_t can_id = static_cast<uint32_t>(id_item->data(Qt::UserRole).toUInt());

        // We don't cache cluster here — just use white as fallback;
        // the next refresh() call will set the correct cluster color
        for (int col = 0; col < COL_COUNT_TOTAL; col++) {
            if (item(row, col)) {
                item(row, col)->setBackground(QBrush(Qt::white));
            }
        }
        (void)can_id;
    }
    highlighted_rows_.clear();
}
