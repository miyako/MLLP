# mllp — 4D Component

The `mllp` 4D component wraps the bundled MLLP CLI executable and exposes a class-based API for receiving and sending HL7 v2 messages from 4D applications.

## Architecture

```
4D application
  └── cs.MLLPServer  or  cs.MLLPClient   (public API)
        └── _MLLPAgent                   (SystemWorker owner, one per CLI process)
              └── mllp CLI               (TCP/TLS, MLLP framing, HL7 parsing)
                    └── MLLP network     (remote EHR / LIS / RIS)
```

The component owns all network operations. The host owns business logic, persistence, and ACK decisions.

## Component structure

```
host-4d/
├── component/mllp/
│   ├── Project/Sources/
│   │   ├── Classes/
│   │   │   ├── _CLI.4dm            internal: resolves and runs the bundled binary
│   │   │   ├── _MLLPAgent.4dm      internal: SystemWorker lifecycle, NDJSON protocol
│   │   │   ├── MLLP.4dm            namespace / documentation class
│   │   │   ├── MLLPServer.4dm      public: inbound listener
│   │   │   └── MLLPClient.4dm      public: outbound connector
│   │   └── Methods/
│   │       ├── _MLLPWorker.4dm     worker process: routes operations to the agent
│   │       ├── _MLLPWatch.4dm      worker process: per-second tick for liveness
│   │       ├── _MLLPCallbacks.4dm  worker process: dispatches host callbacks
│   │       └── _CaptureError.4dm   ON ERR CALL handler
│   └── Resources/bin/
│       ├── macOS/mllp              universal binary (arm64 + x86_64)
│       ├── Windows/mllp.exe        x64 binary
│       ├── SHA256SUMS              checksums
│       └── version.json            version manifest
│
├── tests/host/                     example / test host project
│   └── Project/Sources/Methods/
│       ├── MLLP_start.4dm          starts the listener, registers callbacks
│       ├── MLLP_stop.4dm           graceful shutdown
│       ├── MLLP_onMessage.4dm      persistence-before-ACK callback template
│       ├── MLLP_onStatus.4dm       lifecycle status callback
│       ├── MLLP_persist.4dm        persistence template (replace with real logic)
│       ├── MLLP_audit.4dm          PHI-safe audit logging
│       └── MLLP_statusChanged.4dm  main-process status handler
│
└── scripts/
    └── bundle.sh                   builds CLI binaries into Resources/bin/
```

## Populating the binaries

The CLI binaries are not stored in git. Build them with:

```sh
# from the repository root
bash host-4d/scripts/bundle.sh
```

Requires Go 1.23+, `lipo` (macOS), and a cross-compilation toolchain for Windows.

## Inbound listener (cs.MLLPServer)

```4d
// In onStartup or a supervisor method:
var $server : cs.MLLPServer
var $state : Object

$server:=cs.MLLPServer.new()
$state:=$server.listen(\
    New object("bind"; "127.0.0.1:2575"); \
    New object(\
        "onMessage"; Formula(MLLP_onMessage($1)); \
        "onStatus";  Formula(MLLP_onStatus($1))))

// Store $server so callbacks can reach it.
Use (Storage)
    Storage.mllpServer:=$server
End use
```

**In your onMessage callback** — runs on `MLLP.callbacks.<epoch>`, not on the main process:

```4d
// $1 is the Protocol 1 "message" object.
// Persist first, then ACK. Never call .ack() before persistence succeeds.
var $ok : Boolean
$ok:=My_persist($1)
var $server : cs.MLLPServer
$server:=Storage.mllpServer
If ($ok)
    $server.ack($1.id; "AA"; ""; "")
Else
    $server.ack($1.id; "AE"; "PERSIST_FAILED"; "")
End if
```

## Outbound connector (cs.MLLPClient)

```4d
var $client : cs.MLLPClient
$client:=cs.MLLPClient.new()
$client.connect(\
    New object("host"; "192.168.1.100"; "port"; "2575"); \
    New object("onStatus"; Formula(MLLP_onStatus($1)); "onAck"; Formula(MLLP_onAck($1))))

// Send a message:
$client.send(Generate UUID; $rawHL7)

// Graceful stop:
$client.stop()
```

## Deferred ACK contract

The fundamental rule: `AA` means the **application accepted and durably persisted** the message.

- Never send `AA` just because the frame arrived or the JSON parsed.
- If persistence fails, send `AE` so the sender can retry.
- If 4D crashes before `.ack()` is called, the CLI will not manufacture an `AA`. The timeout outcome is "unknown delivery" — the remote system may retry. Implement idempotent persistence.

## Threading

- `_MLLPAgent` callbacks (`onData`, `onTerminate`, etc.) run on `MLLP.workers.<epoch>`.
- Host callbacks (`onMessage`, `onStatus`) are dispatched to `MLLP.callbacks.<epoch>` — a separate worker.
- Never manipulate forms or interact with UI from callback methods. Use `CALL WORKER` or `Use…End use` to communicate with the main process.

## Restart policy

The default policy restarts the CLI up to 5 times within a 10-minute window, with exponential backoff starting at 1 second. Override via the `restart` option:

```4d
New object(\
    "restart"; New object(\
        "max"; 3; \
        "windowSeconds"; 300; \
        "initialDelayMs"; 2000; \
        "livenessSeconds"; 60))
```

Set `max` to 0 to disable automatic restarts.

## TLS

```4d
New object(\
    "bind"; "0.0.0.0:2575"; \
    "tlsCert"; "/path/to/server.crt"; \
    "tlsKey";  "/path/to/server.key"; \
    "tlsCA";   "/path/to/ca.crt")   // omit for one-way TLS
```

Non-loopback listeners with TLS disabled require explicit acknowledgement of the security risk; the CLI will reject them otherwise.

## Exit codes

| Code | Meaning |
|------|---------|
| 0 | Clean exit |
| 1 | Runtime failure |
| 2 | Protocol or usage error (never restarted) |
| 3 | Negative ACK (send command only) |
| 4 | TLS / authentication failure |
