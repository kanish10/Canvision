#ifndef MAINWINDOW_H
#define MAINWINDOW_H

#include "core/can_interface.h"
#include "core/signal_database.h"
#include "core/thread_safe_queue.h"
#include "fuzz/fuzzer.h"
#include "gui/message_table.h"
#include "gui/signal_plot.h"
#include "gui/cluster_view.h"

#include <QMainWindow>
#include <QTimer>
#include <QLabel>
#include <QCheckBox>
#include <QPushButton>
#include <QComboBox>
#include <QSpinBox>
#include <QRadioButton>
#include <QTextEdit>
#include <QSlider>
#include <QGroupBox>

#include <atomic>
#include <pthread.h>
#include <memory>
#include <chrono>

// Context passed to the reader pthread
struct ReaderContext {
    ICANInterface*            interface;
    ThreadSafeQueue<can_frame>* queue;
    std::atomic<bool>*        running;
};

// Main application window.
class MainWindow : public QMainWindow {
    Q_OBJECT

public:
    explicit MainWindow(ICANInterface* can_iface, bool is_mock, QWidget* parent = nullptr);
    ~MainWindow() override;

protected:
    void closeEvent(QCloseEvent* event) override;

private slots:
    void onTimer();
    void onSignalSelected(uint32_t can_id);
    void onLabelChanged(uint32_t can_id, const QString& label);
    void onRunClustering();
    void onFuzzStartStop();
    void onFuzzTimerTick();

private:
    void buildUi(bool is_mock);
    void updateStatusBar();

    // CAN infrastructure
    ICANInterface*             can_iface_;
    SignalDatabase             signal_db_;
    ThreadSafeQueue<can_frame> queue_;

    // Reader thread
    pthread_t     reader_thread_;
    std::atomic<bool> reader_running_{ false };
    ReaderContext     reader_ctx_;
    static void* readerThreadFunc(void* arg);

    // Fuzzer
    std::unique_ptr<Fuzzer> fuzzer_;
    QTimer*                 fuzz_timer_{ nullptr };

    // GUI widgets
    MessageTable* message_table_{ nullptr };
    SignalPlot*   signal_plot_{ nullptr };
    ClusterView*  cluster_view_{ nullptr };

    QLabel*       status_ids_{ nullptr };
    QLabel*       status_mps_{ nullptr };
    QLabel*       status_uptime_{ nullptr };

    // Statistics tab
    QLabel*       stat_ids_{ nullptr };
    QLabel*       stat_total_frames_{ nullptr };
    QLabel*       stat_mps_{ nullptr };
    QLabel*       stat_uptime_{ nullptr };
    QLabel*       stat_clusters_{ nullptr };

    // Cluster panel
    QSpinBox*     k_spinbox_{ nullptr };

    // Fuzz panel widgets
    QComboBox*    fuzz_id_combo_{ nullptr };
    QRadioButton* fuzz_radio_random_{ nullptr };
    QRadioButton* fuzz_radio_seq_{ nullptr };
    QRadioButton* fuzz_radio_bitflip_{ nullptr };
    QRadioButton* fuzz_radio_boundary_{ nullptr };
    QSlider*      fuzz_delay_slider_{ nullptr };
    QLabel*       fuzz_delay_label_{ nullptr };
    QPushButton*  fuzz_start_btn_{ nullptr };
    QLabel*       fuzz_frames_label_{ nullptr };
    QTextEdit*    fuzz_log_{ nullptr };

    // Main refresh timer
    QTimer* timer_{ nullptr };

    // Timing
    std::chrono::steady_clock::time_point start_time_;
    uint64_t total_frames_received_{ 0 };

    // For msg/sec calculation
    uint64_t frames_last_tick_{ 0 };
    double   mps_{ 0.0 };
};

#endif // MAINWINDOW_H
