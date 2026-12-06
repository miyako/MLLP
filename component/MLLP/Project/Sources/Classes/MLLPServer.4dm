// MLLPServer — manages an inbound MLLP listener (mllp listen).
//
// One MLLPServer instance owns one CLI process lifetime.
// The host application should keep this object alive for as long as the
// listener is needed.
//
// Options (passed to listen()):
//   bind          Text     "IP:port" — required; loopback default "127.0.0.1:2575"
//   tlsCert       Text     path to TLS certificate PEM file
//   tlsKey        Text     path to TLS key PEM file  (required when tlsCert is set)
//   tlsCA         Text     path to CA bundle for mTLS
//   restart       Object   {max, windowSeconds, initialDelayMs, livenessSeconds}
//
// Events (passed to listen()):
//   onMessage     4D.Function   called with the canonical HL7 JSON message object
//   onStatus      4D.Function   called with status/lifecycle events
//   onError       4D.Function   called with structured CLI error objects
//
// After durable persistence, call .ack(id, "AA") — never before.

property state : Object

// listen starts the CLI listener and returns the shared state object.
// The returned state can be watched for status changes.
// $options: bind, tlsCert, tlsKey, tlsCA, restart
// $event: onMessage, onStatus, onError
Function listen($options : Object; $event : Object)->$state : Object
	If (This.state#Null)
		If (Not(This.state.finished))
			$state:=New shared object("status"; "failed"; "error"; "An MLLP listener is already active"; "finished"; True)
			return $state
		End if
	End if
	If ($options=Null)
		$options:=New object
	End if
	If (Value type($options.bind)#Is text)
		$options.bind:="127.0.0.1:2575"
	End if
	If ($event=Null)
		$event:=New object
	End if
	$state:=New shared object(\
		"status"; "starting"; \
		"address"; ""; \
		"error"; ""; \
		"epoch"; Generate UUID; \
		"restarts"; 0; \
		"lastRestartReason"; ""; \
		"stopRequested"; False; \
		"finished"; False; \
		"mode"; "listen")
	This.state:=$state
	// Register event callbacks on the callback worker before the agent can fire events.
	CALL WORKER("MLLP.callbacks."+$state.epoch; "_MLLPCallbacks"; "register"; $state.epoch; $event)
	// Start the watch ticker.
	CALL WORKER("MLLP.watch."+$state.epoch; "_MLLPWatch"; $state)
	// Launch the agent on its dedicated worker.
	CALL WORKER("MLLP.workers."+$state.epoch; "_MLLPWorker"; "start"; $state; \
		New object("mode"; "listen"; "options"; $options; "event"; $event); Null)
	return $state

// ack sends an acknowledgement decision back to the CLI for one inbound message.
// Call this after the message has been durably persisted.
// $id      — the message id from the onMessage event ($1.id)
// $ackCode — "AA" (accepted), "AE" (application error), or "AR" (application reject)
// $errorCode / $errorText — optional for AE/AR; must not contain PHI
Function ack($id : Text; $ackCode : Text; $errorCode : Text; $errorText : Text)
	If (This.state=Null)
		return
	End if
	CALL WORKER("MLLP.workers."+This.state.epoch; "_MLLPWorker"; "ack"; This.state; \
		New object("id"; $id; "ackCode"; $ackCode; "errorCode"; String($errorCode); "errorText"; String($errorText)); Null)

// stop requests graceful shutdown: sends "shutdown" to the CLI, closes stdin,
// and waits for the CLI to exit cleanly.
Function stop()
	If (This.state=Null)
		return
	End if
	If (Not(This.state.finished))
		CALL WORKER("MLLP.workers."+This.state.epoch; "_MLLPWorker"; "stop"; This.state; Null; Null)
	End if

// terminate forces immediate process termination and waits up to 10 seconds
// for the agent to report finished. Use only when stop() has not settled.
Function terminate()->$ok : Boolean
	var $signal : 4D.Signal
	var $deadline : Real
	If (This.state=Null)
		return True
	End if
	If (This.state.finished)
		return True
	End if
	$deadline:=Milliseconds+10000
	CALL WORKER("MLLP.workers."+This.state.epoch; "_MLLPWorker"; "force"; This.state; Null; Null)
	Repeat
		$signal:=New signal
		CALL WORKER("MLLP.workers."+This.state.epoch; "_MLLPWorker"; "active"; This.state; Null; $signal)
		If (Not($signal.wait(3)))
			return False
		End if
		If (Not($signal.active))
			return True
		End if
		DELAY PROCESS(Current process; 6)
	Until (Milliseconds>$deadline)
	$ok:=False

// version runs `mllp version` as a one-shot command and returns the parsed result.
Function version()->$result : Object
	var $cli : cs._CLI
	var $exec : Object
	var $payload : Variant
	var $previous : Text
	var CLI_LastErrors : Collection
	$cli:=cs._CLI.new()
	$exec:=$cli.execute(New collection("version"))
	If (Not($exec.ok))
		return $exec
	End if
	$previous:=Method called on error(ek local)
	CLI_LastErrors:=Null
	ON ERR CALL("_CaptureError"; ek local)
	$payload:=JSON Parse($exec.stdout)
	ON ERR CALL($previous; ek local)
	If ((CLI_LastErrors#Null) | (Value type($payload)#Is object))
		return New object("ok"; False; "error"; New object("code"; "invalid_protocol"; "message"; "CLI version response is not a JSON object"))
	End if
	$result:=New object("ok"; True; "version"; String($payload.version); "protocol"; Num($payload.protocol))
