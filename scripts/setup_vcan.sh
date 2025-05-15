#!/bin/bash
# Sets up a virtual CAN interface for testing (optional, not needed for mock mode)
set -e

echo "Loading vcan kernel module..."
sudo modprobe vcan

echo "Creating vcan0 interface..."
sudo ip link add dev vcan0 type vcan

echo "Bringing up vcan0..."
sudo ip link set up vcan0

echo ""
echo "vcan0 is up and running."
echo "Use 'candump vcan0' to monitor traffic."
echo "Run CANVision with: ./build/CANVision --live --interface vcan0"
