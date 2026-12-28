FROM debian:bookworm-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates cmake g++ make pkg-config librdkafka-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY CMakeLists.txt ./
COPY src ./src
RUN cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DCANVISION_GUI=OFF -DCANVISION_KAFKA=ON \
    && cmake --build build --target canvision-bridge -j2

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates librdkafka1 && rm -rf /var/lib/apt/lists/*
COPY --from=build /src/build/canvision-bridge /usr/local/bin/canvision-bridge
USER 65532:65532
ENTRYPOINT ["canvision-bridge"]
