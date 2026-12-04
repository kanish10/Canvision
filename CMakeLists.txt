cmake_minimum_required(VERSION 3.16)
project(CANVision VERSION 1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
option(CANVISION_GUI "Build the Qt application and offscreen performance harness" ON)
option(CANVISION_KAFKA "Build the headless librdkafka fleet bridge" OFF)
find_package(Threads REQUIRED)

if(CANVISION_KAFKA)
    find_package(PkgConfig REQUIRED)
    pkg_check_modules(RDKAFKA REQUIRED IMPORTED_TARGET rdkafka)
    add_executable(canvision-bridge
        src/bridge/main.cpp
        src/core/mock_can_interface.cpp
        src/core/socketcan_interface.cpp
    )
    target_include_directories(canvision-bridge PRIVATE src)
    target_link_libraries(canvision-bridge PRIVATE PkgConfig::RDKAFKA Threads::Threads)
    target_compile_options(canvision-bridge PRIVATE -Wall -Wextra -Wpedantic)
endif()

if(CANVISION_GUI)
set(CMAKE_AUTOMOC ON)
set(CMAKE_AUTORCC ON)
set(CMAKE_AUTOUIC ON)

# Auto-detect Qt6 cmake config location (common on Ubuntu/Debian)
if(EXISTS "/usr/lib/x86_64-linux-gnu/cmake")
    list(APPEND CMAKE_PREFIX_PATH "/usr/lib/x86_64-linux-gnu/cmake")
endif()

# Try Qt6 first, fall back to Qt5
find_package(Qt6 COMPONENTS Widgets QUIET)
if(NOT Qt6_FOUND)
    find_package(Qt5 5.15 REQUIRED COMPONENTS Widgets)
    message(STATUS "Qt6 not found — using Qt5")
else()
    message(STATUS "Using Qt6")
endif()

set(SOURCES
    src/core/socketcan_interface.cpp
    src/core/mock_can_interface.cpp
    src/core/signal_database.cpp
    src/analysis/feature_extractor.cpp
    src/analysis/kmeans.cpp
    src/fuzz/fuzzer.cpp
    src/gui/mainwindow.cpp
    src/gui/message_table.cpp
    src/gui/signal_plot.cpp
    src/gui/cluster_view.cpp
)

add_executable(CANVision src/main.cpp ${SOURCES})
add_executable(CANVisionPerf perf/measure.cpp ${SOURCES})

foreach(target CANVision CANVisionPerf)
    target_include_directories(${target} PRIVATE src)

    if(Qt6_FOUND)
        target_link_libraries(${target} PRIVATE Qt6::Widgets pthread)
    else()
        target_link_libraries(${target} PRIVATE Qt5::Widgets pthread)
    endif()

    # Compiler warnings
    target_compile_options(${target} PRIVATE
        -Wall
        -Wextra
        -Wpedantic
        -Wno-unused-parameter
    )
endforeach()

endif() # CANVISION_GUI
