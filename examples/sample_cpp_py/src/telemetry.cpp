#include "packet.hpp"

namespace telemetry {

class TelemetryBuffer {
public:
    int push(const TelemetryPacket& pkt, int count) {
        if (count <= 0) {
            return 0;
        }
        int total = 0;
        for (int i = 0; i < count; ++i) {
            total += pkt.payload_size();
        }
        return total;
    }
};

int run_pipeline(int frames) {
    TelemetryPacket pkt;
    TelemetryBuffer buf;
    return buf.push(pkt, frames);
}

}  // namespace telemetry
