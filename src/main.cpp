#include "core/can_interface.h"
#include "core/mock_can_interface.h"
#include "core/socketcan_interface.h"
#include "gui/mainwindow.h"

#include <QApplication>

#include <cstdio>
#include <memory>
#include <string>

int main(int argc, char* argv[]) {
    QApplication app(argc, argv);
    app.setApplicationName("CANVision");
    app.setApplicationVersion("1.0");

    // Parse command-line arguments
    bool        use_mock      = true;
    std::string can_interface = "vcan0";

    for (int i = 1; i < argc; i++) {
        if (std::string(argv[i]) == "--live") {
            use_mock = false;
        }
        if (std::string(argv[i]) == "--interface" && i + 1 < argc) {
            can_interface = argv[i + 1];
            i++;
        }
    }

    // Create the appropriate CAN interface
    std::unique_ptr<ICANInterface> can_iface;

    if (use_mock) {
        can_iface = std::make_unique<MockCANInterface>();
        if (!can_iface->open("mock0")) {
            fprintf(stderr, "Failed to open mock CAN interface\n");
            return 1;
        }
    } else {
        can_iface = std::make_unique<SocketCANInterface>();
        if (!can_iface->open(can_interface)) {
            fprintf(stderr, "Failed to open %s — falling back to mock mode\n",
                    can_interface.c_str());
            can_iface = std::make_unique<MockCANInterface>();
            can_iface->open("mock0");
            use_mock = true;
        }
    }

    // Build and show the main window
    MainWindow window(can_iface.get(), use_mock);

    QString title = QString("CANVision — Real-Time CAN Bus Analyzer  %1")
        .arg(use_mock ? "[Mock Mode]"
                      : QString("[Live: %1]").arg(QString::fromStdString(can_interface)));
    window.setWindowTitle(title);
    window.resize(1280, 720);
    window.show();

    int ret = app.exec();

    window.stopReaderAndDrain();
    can_iface->close();
    return ret;
}
