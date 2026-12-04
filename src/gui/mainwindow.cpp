#include "mainwindow.h"
#include "analysis/feature_extractor.h"
#include "analysis/kmeans.h"

#include <QSplitter>
#include <QTabWidget>
#include <QVBoxLayout>
#include <QHBoxLayout>
#include <QStatusBar>
#include <QWidget>
#include <QGroupBox>
#include <QLabel>
#include <QPushButton>
#include <QCheckBox>
#include <QComboBox>
#include <QSpinBox>
#include <QRadioButton>
#include <QSlider>
#include <QTextEdit>
#include <QScrollArea>
#include <QCloseEvent>

#include <cstdio>
#include <algorithm>
#include <thread>

// ── Reader thread ─────────────────────────────────────────────────────────────

void* MainWindow::readerThreadFunc(void* arg) {
    auto* ctx = static_cast<ReaderContext*>(arg);
    can_frame frame;
    while (ctx->running->load()) {
        if (ctx->interface->readFrame(frame)) {
            ctx->frames_read->fetch_add(1, std::memory_order_relaxed);
            ctx->queue->push(frame);
        }
    }
    ctx->finished->store(true);
    return nullptr;
}

// ── Constructor / Destructor ──────────────────────────────────────────────────

MainWindow::MainWindow(ICANInterface* can_iface, bool is_mock, QWidget* parent)
    : QMainWindow(parent)
    , can_iface_(can_iface)
    , start_time_(std::chrono::steady_clock::now())
{
    buildUi(is_mock);

    fuzzer_ = std::make_unique<Fuzzer>(can_iface_);

    // Start reader pthread
    reader_running_ = true;
    reader_finished_ = false;
    reader_ctx_     = { can_iface_, &queue_, &reader_running_, &reader_finished_, &frames_read_ };
    measurement_start_ = std::chrono::steady_clock::now();
    if (pthread_create(&reader_thread_, nullptr, readerThreadFunc, &reader_ctx_) != 0) {
        fprintf(stderr, "MainWindow: failed to create reader thread\n");
        reader_running_ = false;
        reader_finished_ = true;
    } else {
        reader_joinable_ = true;
    }

    // Refresh timer every 50ms
    timer_ = new QTimer(this);
    connect(timer_, &QTimer::timeout, this, &MainWindow::onTimer);
    timer_->start(50);

    // Fuzz counter update timer
    fuzz_timer_ = new QTimer(this);
    fuzz_timer_->setInterval(200);
    connect(fuzz_timer_, &QTimer::timeout, this, &MainWindow::onFuzzTimerTick);
}

MainWindow::~MainWindow() {
    if (fuzzer_) fuzzer_->stop();
    stopReaderAndDrain();
}

void MainWindow::stopReaderAndDrain() {
    timer_->stop();
    if (!reader_joinable_) return;
    reader_running_ = false;
    // A blocked queue push needs the consumer to keep draining during shutdown.
    while (!reader_finished_.load()) {
        onTimer();
        std::this_thread::yield();
    }
    pthread_join(reader_thread_, nullptr);
    reader_joinable_ = false;
    onTimer();
    measurement_duration_ = std::chrono::duration<double>(
        std::chrono::steady_clock::now() - measurement_start_).count();
}

void MainWindow::closeEvent(QCloseEvent* event) {
    if (fuzzer_) fuzzer_->stop();
    stopReaderAndDrain();
    event->accept();
}

// ── UI Construction ───────────────────────────────────────────────────────────

void MainWindow::buildUi(bool is_mock) {
    auto* central = new QWidget(this);
    setCentralWidget(central);

    auto* root_layout = new QVBoxLayout(central);
    root_layout->setContentsMargins(4, 4, 4, 4);
    root_layout->setSpacing(4);

    // ── Main horizontal splitter ──────────────────────────────────────────
    auto* splitter = new QSplitter(Qt::Horizontal, central);

    // Left panel: message table
    auto* left_widget = new QWidget(splitter);
    auto* left_layout = new QVBoxLayout(left_widget);
    left_layout->setContentsMargins(0, 0, 0, 0);

    auto* table_label = new QLabel("<b>Live CAN Messages</b>", left_widget);
    left_layout->addWidget(table_label);

    message_table_ = new MessageTable(left_widget);
    left_layout->addWidget(message_table_);

    connect(message_table_, &MessageTable::signalSelected,
            this, &MainWindow::onSignalSelected);
    connect(message_table_, &MessageTable::labelChanged,
            this, &MainWindow::onLabelChanged);

    // Right panel: tab widget
    auto* tabs = new QTabWidget(splitter);

    // ── Tab 1: Signal Plot ────────────────────────────────────────────────
    auto* plot_widget = new QWidget();
    auto* plot_layout = new QVBoxLayout(plot_widget);
    plot_layout->setContentsMargins(4, 4, 4, 4);

    auto* decode_check = new QCheckBox("16-bit Decoded (bytes 0-1)", plot_widget);
    plot_layout->addWidget(decode_check);

    signal_plot_ = new SignalPlot(plot_widget);
    plot_layout->addWidget(signal_plot_);

    connect(decode_check, &QCheckBox::toggled, signal_plot_, &SignalPlot::setDecoded);

    tabs->addTab(plot_widget, "Signal Plot");

    // ── Tab 2: Cluster View ───────────────────────────────────────────────
    auto* cluster_widget = new QWidget();
    auto* cluster_layout = new QVBoxLayout(cluster_widget);
    cluster_layout->setContentsMargins(4, 4, 4, 4);

    auto* ctrl_row = new QHBoxLayout();
    auto* run_btn  = new QPushButton("Run Clustering", cluster_widget);
    auto* k_label  = new QLabel("k =", cluster_widget);
    k_spinbox_     = new QSpinBox(cluster_widget);
    k_spinbox_->setRange(2, 8);
    k_spinbox_->setValue(4);
    ctrl_row->addWidget(run_btn);
    ctrl_row->addWidget(k_label);
    ctrl_row->addWidget(k_spinbox_);
    ctrl_row->addStretch();
    cluster_layout->addLayout(ctrl_row);

    cluster_view_ = new ClusterView(cluster_widget);
    cluster_layout->addWidget(cluster_view_);

    connect(run_btn, &QPushButton::clicked, this, &MainWindow::onRunClustering);

    tabs->addTab(cluster_widget, "Cluster View");

    // ── Tab 3: Fuzz Testing ───────────────────────────────────────────────
    auto* fuzz_widget = new QWidget();
    auto* fuzz_layout = new QVBoxLayout(fuzz_widget);
    fuzz_layout->setContentsMargins(8, 8, 8, 8);

    auto* fuzz_id_row = new QHBoxLayout();
    fuzz_id_row->addWidget(new QLabel("Target CAN ID:"));
    fuzz_id_combo_ = new QComboBox(fuzz_widget);
    fuzz_id_row->addWidget(fuzz_id_combo_);
    fuzz_id_row->addStretch();
    fuzz_layout->addLayout(fuzz_id_row);

    auto* mode_group = new QGroupBox("Fuzz Mode", fuzz_widget);
    auto* mode_layout = new QVBoxLayout(mode_group);
    fuzz_radio_random_   = new QRadioButton("Random", mode_group);
    fuzz_radio_seq_      = new QRadioButton("Sequential", mode_group);
    fuzz_radio_bitflip_  = new QRadioButton("Bit Flip", mode_group);
    fuzz_radio_boundary_ = new QRadioButton("Boundary Values", mode_group);
    fuzz_radio_random_->setChecked(true);
    mode_layout->addWidget(fuzz_radio_random_);
    mode_layout->addWidget(fuzz_radio_seq_);
    mode_layout->addWidget(fuzz_radio_bitflip_);
    mode_layout->addWidget(fuzz_radio_boundary_);
    fuzz_layout->addWidget(mode_group);

    auto* delay_row = new QHBoxLayout();
    delay_row->addWidget(new QLabel("Delay (ms):"));
    fuzz_delay_slider_ = new QSlider(Qt::Horizontal, fuzz_widget);
    fuzz_delay_slider_->setRange(10, 1000);
    fuzz_delay_slider_->setValue(100);
    fuzz_delay_label_ = new QLabel("100 ms", fuzz_widget);
    delay_row->addWidget(fuzz_delay_slider_);
    delay_row->addWidget(fuzz_delay_label_);
    fuzz_layout->addLayout(delay_row);

    connect(fuzz_delay_slider_, &QSlider::valueChanged, [this](int v) {
        fuzz_delay_label_->setText(QString::number(v) + " ms");
    });

    fuzz_start_btn_ = new QPushButton("Start Fuzzing", fuzz_widget);
    fuzz_layout->addWidget(fuzz_start_btn_);

    fuzz_frames_label_ = new QLabel("Frames sent: 0", fuzz_widget);
    fuzz_layout->addWidget(fuzz_frames_label_);

    fuzz_layout->addWidget(new QLabel("Last frames (hex):"));
    fuzz_log_ = new QTextEdit(fuzz_widget);
    fuzz_log_->setReadOnly(true);
    fuzz_log_->setMaximumHeight(150);
    fuzz_layout->addWidget(fuzz_log_);

    fuzz_layout->addStretch();
    connect(fuzz_start_btn_, &QPushButton::clicked, this, &MainWindow::onFuzzStartStop);

    tabs->addTab(fuzz_widget, "Fuzz Testing");

    // ── Tab 4: Statistics ─────────────────────────────────────────────────
    auto* stat_widget = new QWidget();
    auto* stat_layout = new QVBoxLayout(stat_widget);
    stat_layout->setContentsMargins(12, 12, 12, 12);

    auto mkRow = [&](const QString& label, QLabel*& out_label) {
        auto* row = new QHBoxLayout();
        row->addWidget(new QLabel("<b>" + label + "</b>"));
        out_label = new QLabel("—");
        row->addWidget(out_label);
        row->addStretch();
        stat_layout->addLayout(row);
    };

    mkRow("Unique CAN IDs:",     stat_ids_);
    mkRow("Total Frames:",       stat_total_frames_);
    mkRow("Messages / sec:",     stat_mps_);
    mkRow("Uptime:",             stat_uptime_);
    mkRow("Cluster summary:",    stat_clusters_);

    stat_layout->addStretch();
    tabs->addTab(stat_widget, "Statistics");

    // ── Assemble splitter ─────────────────────────────────────────────────
    splitter->addWidget(left_widget);
    splitter->addWidget(tabs);
    splitter->setStretchFactor(0, 2);
    splitter->setStretchFactor(1, 3);

    root_layout->addWidget(splitter);

    // ── Status bar ────────────────────────────────────────────────────────
    auto* status_widget = new QWidget();
    auto* status_layout = new QHBoxLayout(status_widget);
    status_layout->setContentsMargins(4, 0, 4, 0);

    status_ids_    = new QLabel("IDs: 0");
    status_mps_    = new QLabel("Msgs/sec: 0");
    status_uptime_ = new QLabel("Uptime: 00:00:00");

    auto* mode_label = new QLabel(is_mock ? "[Mock Mode]" : "[Live Mode]");
    mode_label->setStyleSheet(is_mock ? "color: #00AA00; font-weight: bold;"
                                      : "color: #FF6600; font-weight: bold;");

    status_layout->addWidget(status_ids_);
    status_layout->addWidget(new QLabel("|"));
    status_layout->addWidget(status_mps_);
    status_layout->addWidget(new QLabel("|"));
    status_layout->addWidget(status_uptime_);
    status_layout->addStretch();
    status_layout->addWidget(mode_label);

    statusBar()->addPermanentWidget(status_widget, 1);
}

// ── Timer callback (main refresh) ────────────────────────────────────────────

void MainWindow::onTimer() {
    // Drain queue into signal database
    can_frame frame;
    uint64_t drained = 0;
    while (queue_.tryPop(frame)) {
        signal_db_.update(frame);
        total_frames_received_++;
        drained++;
    }

    // Update msg/sec (simple rolling average)
    mps_ = mps_ * 0.8 + (drained / 0.05) * 0.2;  // 50ms interval

    // Get snapshot for GUI
    auto snapshot = signal_db_.getSnapshot();

    // Populate fuzz ID combo if needed
    if (fuzz_id_combo_->count() != static_cast<int>(snapshot.size())) {
        uint32_t current_id = 0;
        if (fuzz_id_combo_->currentIndex() >= 0) {
            current_id = fuzz_id_combo_->currentData().toUInt();
        }
        fuzz_id_combo_->clear();
        for (const auto& state : snapshot) {
            char buf[12];
            snprintf(buf, sizeof(buf), "0x%03X", state.id);
            fuzz_id_combo_->addItem(QString(buf), static_cast<uint>(state.id));
        }
        // Restore selection
        for (int i = 0; i < fuzz_id_combo_->count(); i++) {
            if (fuzz_id_combo_->itemData(i).toUInt() == current_id) {
                fuzz_id_combo_->setCurrentIndex(i);
                break;
            }
        }
    }

    // Refresh GUI panels
    message_table_->refresh(snapshot);
    signal_plot_->refresh(snapshot);
    cluster_view_->refresh(snapshot);

    updateStatusBar();

    // Update statistics tab
    stat_ids_->setText(QString::number(snapshot.size()));
    stat_total_frames_->setText(QString::number(total_frames_received_));
    char mps_buf[32];
    snprintf(mps_buf, sizeof(mps_buf), "%.1f", mps_);
    stat_mps_->setText(QString(mps_buf));

    auto now = std::chrono::steady_clock::now();
    auto elapsed = std::chrono::duration_cast<std::chrono::seconds>(now - start_time_).count();
    stat_uptime_->setText(QString("%1:%2:%3")
        .arg(elapsed / 3600, 2, 10, QChar('0'))
        .arg((elapsed % 3600) / 60, 2, 10, QChar('0'))
        .arg(elapsed % 60, 2, 10, QChar('0')));

    // Cluster summary
    int cluster_counts[5] = { 0, 0, 0, 0, 0 };
    for (const auto& s : snapshot) {
        int c = s.cluster_assignment;
        if (c >= 0 && c < 4) cluster_counts[c]++;
        else cluster_counts[4]++;
    }
    char cbuf[128];
    snprintf(cbuf, sizeof(cbuf),
        "C0:%d  C1:%d  C2:%d  C3:%d  Unassigned:%d",
        cluster_counts[0], cluster_counts[1],
        cluster_counts[2], cluster_counts[3], cluster_counts[4]);
    stat_clusters_->setText(QString(cbuf));
}

void MainWindow::updateStatusBar() {
    auto now = std::chrono::steady_clock::now();
    auto elapsed = std::chrono::duration_cast<std::chrono::seconds>(now - start_time_).count();

    status_ids_->setText(QString("IDs: %1").arg(signal_db_.size()));

    char mps_buf[32];
    snprintf(mps_buf, sizeof(mps_buf), "Msgs/sec: %.0f", mps_);
    status_mps_->setText(QString(mps_buf));

    status_uptime_->setText(QString("Uptime: %1:%2:%3")
        .arg(elapsed / 3600, 2, 10, QChar('0'))
        .arg((elapsed % 3600) / 60, 2, 10, QChar('0'))
        .arg(elapsed % 60, 2, 10, QChar('0')));
}

// ── Slots ─────────────────────────────────────────────────────────────────────

void MainWindow::onSignalSelected(uint32_t can_id) {
    signal_plot_->setSignalId(can_id);
}

void MainWindow::onLabelChanged(uint32_t can_id, const QString& label) {
    signal_db_.setLabel(can_id, label.toStdString());
}

void MainWindow::onRunClustering() {
    auto snapshot = signal_db_.getSnapshot();
    auto features = FeatureExtractor::extractAll(snapshot);

    if (features.size() < 2) return;

    // Normalize before clustering
    FeatureExtractor::normalize(features);

    int k = k_spinbox_->value();
    auto result = KMeans::cluster(features, k);

    // Write cluster assignments back to database
    for (size_t i = 0; i < features.size(); i++) {
        signal_db_.setCluster(features[i].can_id, result.assignments[i]);
    }

    // Refresh cluster view with updated assignments
    auto updated = signal_db_.getSnapshot();
    cluster_view_->updateClusters(updated);
    message_table_->refresh(updated);
}

void MainWindow::onFuzzStartStop() {
    if (!fuzzer_) return;

    if (fuzzer_->isRunning()) {
        fuzzer_->stop();
        fuzz_start_btn_->setText("Start Fuzzing");
        fuzz_timer_->stop();
        return;
    }

    // Get target ID
    if (fuzz_id_combo_->currentIndex() < 0) return;
    uint32_t target_id = fuzz_id_combo_->currentData().toUInt();

    // Get mode
    FuzzMode mode = FuzzMode::RANDOM;
    if (fuzz_radio_seq_->isChecked())      mode = FuzzMode::SEQUENTIAL;
    else if (fuzz_radio_bitflip_->isChecked()) mode = FuzzMode::BITFLIP;
    else if (fuzz_radio_boundary_->isChecked()) mode = FuzzMode::BOUNDARY;

    int delay_ms = fuzz_delay_slider_->value();
    fuzzer_->start(target_id, mode, delay_ms);
    fuzz_start_btn_->setText("Stop Fuzzing");
    fuzz_timer_->start();
}

void MainWindow::onFuzzTimerTick() {
    if (!fuzzer_) return;
    uint64_t sent = fuzzer_->framesSent();
    fuzz_frames_label_->setText(QString("Frames sent: %1").arg(sent));

    if (sent > 0) {
        // Add a fake log entry showing a hex frame (we don't capture actual frames here,
        // but show count-based entries)
        char buf[64];
        snprintf(buf, sizeof(buf), "Frame #%llu sent to target ID",
                 static_cast<unsigned long long>(sent));
        fuzz_log_->append(QString(buf));

        // Keep only last 20 lines
        QTextDocument* doc = fuzz_log_->document();
        while (doc->lineCount() > 20) {
            QTextCursor cursor(doc);
            cursor.movePosition(QTextCursor::Start);
            cursor.movePosition(QTextCursor::Down, QTextCursor::KeepAnchor);
            cursor.removeSelectedText();
        }
    }
}
