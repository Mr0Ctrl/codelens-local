#pragma once

namespace telemetry {

struct PacketHeader {
    int id;
    int length;
};

class BasePacket {
public:
    virtual int payload_size() const = 0;
};

class TelemetryPacket : public BasePacket {
public:
    int payload_size() const { return 64; }
    int scale(int factor) const { return factor * 64; }
    double scale(double factor) const { return factor * 64.0; }
};

}  // namespace telemetry
