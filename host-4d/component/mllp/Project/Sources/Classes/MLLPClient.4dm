// MLLPClient — manages a persistent outbound MLLP connection (mllp connect).
//
// One MLLPClient instance owns one CLI process lifetime.
//
// Options (passed to connect()):
//   host          Text     remote host — required
//   port          Text     remote port — default "2575"
//   tlsCert       Text     path to TLS client certificate PEM
//   tlsKey        Text     path to TLS client key PEM
//   tlsCA         Text     path to CA bundle for server cert verification
//   tlsServerName Text     SNI server name override
//   restart       Object   {max, windowSeconds, initialDelayMs, livenessSeconds}
//
// Events (passed to connect()):
//   onStatus      4D.Function   called with connection lifecycle events
//   onAck         4D.Function   called when a remote ACK is received
//   onError       4D.Function   called with structured CLI error objects

property state : Object

// connect starts a persistent outbound connection to a remote MLLP system.
Function connect($options : Object; $event : Object)->$state : Object
	If (This.state#Null)
		If (Not(This.state.finished))
			$state:=New shared object("status"; "failed"; "error"; "An MLLP connection is already active"; "finished"; True)
			return $state
		End if
	End if
	If ($options=Null)
		$options:=New object
	End if
	If (Value type($options.host)#Is text)
		$state:=New shared object("status"; "failed"; "error"; "connect: host is required"; "finished"; True)
		return $state
	End if
	If (Value type($options.port)#Is text)
		$options.port:="2575"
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
		"mode"; "connect")
	This.state:=$state
	CALL WORKER("MLLP.callbacks."+$state.epoch; "_MLLPCallbacks"; "register"; $state.epoch; $event)
	CALL WORKER("MLLP.watch."+$state.epoch; "_MLLPWatch"; $state)
	CALL WORKER("MLLP.workers."+$state.epoch; "_MLLPWorker"; "start"; $state; \
		New object("mode"; "connect"; "options"; $options; "event"; $event); Null)
	return $state

// send asks the CLI to transmit an outbound HL7 message.
// $id  — host-generated correlation identifier (returned in the onAck callback)
// $raw — raw ER7 string
Function send($id : Text; $raw : Text)
	If (This.state=Null)
		return
	End if
	CALL WORKER("MLLP.workers."+This.state.epoch; "_MLLPWorker"; "send"; This.state; \
		New object("id"; $id; "raw"; $raw); Null)

// stop requests graceful shutdown.
Function stop()
	If (This.state=Null)
		return
	End if
	If (Not(This.state.finished))
		CALL WORKER("MLLP.workers."+This.state.epoch; "_MLLPWorker"; "stop"; This.state; Null; Null)
	End if

// terminate forces immediate process termination.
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
