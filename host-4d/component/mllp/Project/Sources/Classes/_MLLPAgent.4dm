// _MLLPAgent — owns one mllp CLI process lifetime.
//
// Responsibilities:
//   - Launch the CLI via 4D.SystemWorker
//   - Accumulate chunked stdout into complete NDJSON lines
//   - Dispatch each line to the appropriate handler
//   - Drive the Protocol 1 handshake (hello after ready)
//   - Enforce the deferred-ACK contract (never send AA before the host confirms persistence)
//   - Manage bounded restart with exponential backoff
//   - Shut down gracefully: shutdown → closeInput → wait → terminate
//
// Threading: all callbacks run on the named worker "MLLP.workers.<baseEpoch>".
// Host callbacks (onMessage, onStatus) are dispatched to "MLLP.callbacks.<baseEpoch>"
// so they never execute on the .workers process.

property worker : 4D.SystemWorker
property state : Object
property event : Object
property buffer : Text
property epoch : Text
property baseEpoch : Text
property run : Integer
property sequence : Real
property ready : Boolean
property closing : Boolean
property finalized : Boolean
property hung : Boolean
property restartPending : Boolean
property restartAt : Real
property lastFrameAt : Real
property hungAt : Real
property restartTimes : Collection
property restartPolicy : Object
property mode : Text
property options : Object
property callbackWorker : Text
property diagnostic : Text

Class constructor($mode : Text; $options : Object; $state : Object; $event : Object)
	// $mode is "listen" or "connect"
	This.mode:=$mode
	This.options:=$options
	This.state:=$state
	This.event:=$event
	This.buffer:=""
	This.diagnostic:=""
	This.baseEpoch:=$state.epoch
	This.epoch:=$state.epoch
	This.run:=0
	This.sequence:=0
	This.ready:=False
	This.closing:=False
	This.finalized:=False
	This.hung:=False
	This.restartPending:=False
	This.restartTimes:=New collection
	This.callbackWorker:="MLLP.callbacks."+This.baseEpoch

// --- Launch ---

Function launch()
	var $resolved : Object
	var $command : Text
	var $policy : Object
	This._notify("starting")
	$resolved:=cs._CLI.new().resolve()
	If (Not($resolved.ok))
		This._fail($resolved.error.code+": "+$resolved.error.message)
		return
	End if
	$policy:=This._parsRestartPolicy(This.options.restart)
	If (Not($policy.ok))
		This._fail($policy.error)
		return
	End if
	This.restartPolicy:=$policy.policy
	$command:=cs._CLI.new().quote($resolved.file.platformPath)
	Case of
		: (This.mode="listen")
			$command+=" listen"
			$command+=" --bind "+cs._CLI.new().quote(String(This.options.bind))
			If (Value type(This.options.tlsCert)=Is text)
				$command+=" --tls-cert "+cs._CLI.new().quote(This.options.tlsCert)
				$command+=" --tls-key "+cs._CLI.new().quote(This.options.tlsKey)
			End if
			If (Value type(This.options.tlsCA)=Is text)
				$command+=" --tls-ca "+cs._CLI.new().quote(This.options.tlsCA)
			End if
		: (This.mode="connect")
			$command+=" connect"
			$command+=" --host "+cs._CLI.new().quote(String(This.options.host))
			$command+=" --port "+cs._CLI.new().quote(String(This.options.port))
			If (Value type(This.options.tlsCert)=Is text)
				$command+=" --tls-cert "+cs._CLI.new().quote(This.options.tlsCert)
				$command+=" --tls-key "+cs._CLI.new().quote(This.options.tlsKey)
			End if
			If (Value type(This.options.tlsCA)=Is text)
				$command+=" --tls-ca "+cs._CLI.new().quote(This.options.tlsCA)
			End if
			If (Value type(This.options.tlsServerName)=Is text)
				$command+=" --tls-server-name "+cs._CLI.new().quote(This.options.tlsServerName)
			End if
	End case
	This._spawn($command; $resolved.file.parent)

Function _spawn($command : Text; $dir : 4D.Folder)
	var $previous : Text
	var CLI_LastErrors : Collection
	This.ready:=False
	This.hung:=False
	This.lastFrameAt:=Milliseconds
	$previous:=Method called on error(ek local)
	CLI_LastErrors:=Null
	ON ERR CALL("_CaptureError"; ek local)
	This.worker:=4D.SystemWorker.new($command; This)
	ON ERR CALL($previous; ek local)
	If ((This.worker=Null) | (CLI_LastErrors#Null))
		CLI_LastErrors:=Null
		This._fail("Could not launch mllp CLI")
		return
	End if

// --- SystemWorker callbacks ---

// dataType, encoding, hideWindow are read by 4D.SystemWorker as options when
// This is passed as the options object in .new().
Function get dataType()->$v : Text
	$v:="text"

Function get encoding()->$v : Text
	$v:="UTF-8"

Function get hideWindow()->$v : Boolean
	$v:=True

Function onData($worker : 4D.SystemWorker; $event : Object)
	var $position : Integer
	var $line : Text
	var $message : Variant
	var $previous : Text
	var CLI_LastErrors : Collection
	If (This.closing | This.hung)
		return
	End if
	This.lastFrameAt:=Milliseconds
	This.buffer+=$event.data
	// 4 MiB matches the CLI's MaxStdioFrame constant.
	If (Length(This.buffer)>4194304)
		This._fail("MLLP output exceeded the stdout frame limit")
		This._stop()
		return
	End if
	$position:=Position(Char(10); This.buffer; *)
	While ($position>0)
		$line:=Substring(This.buffer; 1; $position-1)
		This.buffer:=Substring(This.buffer; $position+1)
		$previous:=Method called on error(ek local)
		CLI_LastErrors:=Null
		ON ERR CALL("_CaptureError"; ek local)
		$message:=JSON Parse($line)
		ON ERR CALL($previous; ek local)
		If ((CLI_LastErrors#Null) | (Value type($message)#Is object))
			This._fail("Invalid MLLP stdout: not a JSON object")
			This._stop()
			return
		End if
		If ((Value type($message.protocol)#Is real) & (Value type($message.protocol)#Is longint))
			This._fail("Invalid MLLP protocol field type")
			This._stop()
			return
		End if
		If ($message.protocol#1)
			This._fail("Unsupported MLLP protocol version: "+String($message.protocol))
			This._stop()
			return
		End if
		If (Value type($message.kind)#Is text)
			This._fail("Invalid MLLP message: missing kind")
			This._stop()
			return
		End if
		This._dispatch($message)
		$position:=Position(Char(10); This.buffer; *)
	End while

Function onDataError($worker : 4D.SystemWorker; $event : Object)
	// Accumulate stderr for diagnostics. Never log payload content.
	This.diagnostic:=Substring(This.diagnostic+$event.data; 1; 4096)

Function onError($worker : 4D.SystemWorker; $event : Object)
	If (Length(This.diagnostic)>0)
		This._fail("MLLP system worker error: "+This.diagnostic)
	Else
		This._fail("MLLP system worker failed")
	End if

Function onTerminate($worker : 4D.SystemWorker; $event : Object)
	If (Not(This.closing) & (This.state.status#"failed"))
		var $reason : Text
		var $restart : Object
		$reason:=This._exitReason($worker.exitCode; This.ready; This.hung)
		If (This.state.stopRequested)
			$reason:=""
		End if
		If ($reason#"")
			$restart:=This._scheduleRestart($reason)
			If ($restart.scheduled)
				return
			End if
			If ($restart.limited)
				This._fail("MLLP restart limit reached ("+$reason+")"+Choose(Length(This.diagnostic)>0; ": "+This.diagnostic; ""))
				This._finish()
				return
			End if
		End if
		If (Length(This.diagnostic)>0)
			This._fail(This.diagnostic)
		Else
			This._fail("MLLP CLI exited unexpectedly: "+String($worker.exitCode))
		End if
	End if
	This._finish()

// --- Message dispatch ---

Function _dispatch($msg : Object)
	Case of
		: ($msg.kind="ready")
			This._onReady($msg)
		: ($msg.kind="message")
			This._onMessage($msg)
		: ($msg.kind="status")
			This._onConnectionStatus($msg)
		: ($msg.kind="sent")
			// ACK was transmitted to the remote peer; nothing for the host to do.
		: ($msg.kind="ack")
			// Remote ACK received in connect mode; forward to host callback.
			This._onRemoteACK($msg)
		: ($msg.kind="error")
			// Structured error from the CLI; forward to host.
			This._onCLIError($msg)
		: ($msg.kind="stopped")
			This.closing:=True
			This._finish()
		Else
			// Unknown kinds are ignored; forward-compatibility with future protocol versions.
	End case

Function _onReady($msg : Object)
	var $hello : Object
	If (This.ready)
		This._fail("Duplicate ready message from CLI")
		This._stop()
		return
	End if
	// Send Protocol 1 hello immediately after ready.
	This.sequence+=1
	$hello:=New object("protocol"; 1; "kind"; "hello"; "epoch"; This.epoch; "seq"; This.sequence)
	This._write($hello)
	If (This.closing)
		return
	End if
	This.ready:=True
	Use (This.state)
		This.state.status:="running"
		This.state.address:=String($msg.address)
		This.state.mode:=String($msg.mode)
	End use
	This._notify("ready"; New object("address"; $msg.address; "mode"; $msg.mode))

Function _onMessage($msg : Object)
	// Forward the inbound HL7 message to the host callback worker.
	// The host must call .ack(id, "AA"/"AE"/"AR") after durable persistence.
	// No ACK is ever sent automatically.
	If (Not(This.ready))
		return
	End if
	CALL WORKER(This.callbackWorker; "_MLLPCallbacks"; "message"; This.baseEpoch; $msg)

Function _onConnectionStatus($msg : Object)
	CALL WORKER(This.callbackWorker; "_MLLPCallbacks"; "status"; This.baseEpoch; $msg)

Function _onRemoteACK($msg : Object)
	CALL WORKER(This.callbackWorker; "_MLLPCallbacks"; "ack"; This.baseEpoch; $msg)

Function _onCLIError($msg : Object)
	CALL WORKER(This.callbackWorker; "_MLLPCallbacks"; "error"; This.baseEpoch; $msg)

// --- Host API (called from _MLLPWorker) ---

// ack sends an acknowledgement decision back to the CLI for one inbound message.
// $id is the CLI message id from the message event.
// $ackCode is "AA", "AE", or "AR".
// $errorCode / $errorText are optional and must not contain PHI.
Function ack($id : Text; $ackCode : Text; $errorCode : Text; $errorText : Text)
	var $frame : Object
	If (Not(This.ready) | This.closing)
		return
	End if
	If (New collection("AA"; "AE"; "AR").indexOf($ackCode)<0)
		This._fail("Invalid ackCode: "+$ackCode)
		return
	End if
	This.sequence+=1
	$frame:=New object(\
		"protocol"; 1; \
		"kind"; "ack"; \
		"id"; $id; \
		"epoch"; This.epoch; \
		"seq"; This.sequence; \
		"ackCode"; $ackCode)
	If ($errorCode#"")
		$frame.errorCode:=$errorCode
	End if
	If ($errorText#"")
		$frame.errorText:=$errorText
	End if
	This._write($frame)

// send asks the CLI to transmit an outbound HL7 message (connect mode).
// $id is a host-generated correlation identifier.
// $raw is the raw ER7 string.
Function send($id : Text; $raw : Text)
	var $frame : Object
	If (Not(This.ready) | This.closing)
		return
	End if
	This.sequence+=1
	$frame:=New object(\
		"protocol"; 1; \
		"kind"; "send"; \
		"id"; $id; \
		"epoch"; This.epoch; \
		"seq"; This.sequence; \
		"hl7"; New object("raw"; $raw))
	This._write($frame)

// ping sends a liveness check.
Function ping()
	var $frame : Object
	If (Not(This.ready) | This.closing)
		return
	End if
	This.sequence+=1
	$frame:=New object("protocol"; 1; "kind"; "ping"; "epoch"; This.epoch; "seq"; This.sequence)
	This._write($frame)

// --- Lifecycle ---

Function tick()
	// Called once per second from the watch worker.
	If (This.finalized)
		return
	End if
	If (This.restartPending)
		If (This.state.stopRequested)
			This.restartPending:=False
			This.closing:=True
			This._finish()
			return
		End if
		If (Milliseconds>=This.restartAt)
			This._relaunch()
		End if
		return
	End if
	If (This.worker=Null)
		return
	End if
	If (This.hung)
		If ((Milliseconds-This.hungAt)>3500)
			This.worker.terminate()
		End if
		return
	End if
	// Liveness: if the CLI has gone silent past the policy threshold, close its stdin.
	If (This.ready & Not(This.closing) & (This.restartPolicy#Null))
		If ((Milliseconds-This.lastFrameAt)>(This.restartPolicy.livenessSeconds*1000))
			This.hung:=True
			This.hungAt:=Milliseconds
			This.worker.closeInput()
		End if
	End if

Function _stop()
	// Graceful: send shutdown command, then close stdin.
	If (Not(This.closing))
		This.closing:=True
		If (This.worker#Null)
			If (This.ready)
				This.sequence+=1
				This._write(New object("protocol"; 1; "kind"; "shutdown"; "epoch"; This.epoch; "seq"; This.sequence))
			End if
			This.worker.closeInput()
		Else
			This._finish()
		End if
	End if

Function _force()
	This.closing:=True
	If (This.worker#Null)
		This.worker.terminate()
	Else
		This._finish()
	End if

Function _relaunch()
	This.restartPending:=False
	If (This.state.stopRequested | This.closing)
		This.closing:=True
		This._finish()
		return
	End if
	This.run+=1
	This.epoch:=This.baseEpoch+".r"+String(This.run)
	This.sequence:=0
	This.buffer:=""
	This.diagnostic:=""
	This._spawn(This._buildCommand(); Folder("/RESOURCES").folder("bin").folder(Choose(Is macOS; "macOS"; "Windows")))

Function _buildCommand()->$command : Text
	// Re-constructs the CLI command string for restarts; mirrors launch().
	var $resolved : Object
	$resolved:=cs._CLI.new().resolve()
	If (Not($resolved.ok))
		return ""
	End if
	$command:=cs._CLI.new().quote($resolved.file.platformPath)
	Case of
		: (This.mode="listen")
			$command+=" listen --bind "+cs._CLI.new().quote(String(This.options.bind))
			If (Value type(This.options.tlsCert)=Is text)
				$command+=" --tls-cert "+cs._CLI.new().quote(This.options.tlsCert)
				$command+=" --tls-key "+cs._CLI.new().quote(This.options.tlsKey)
			End if
			If (Value type(This.options.tlsCA)=Is text)
				$command+=" --tls-ca "+cs._CLI.new().quote(This.options.tlsCA)
			End if
		: (This.mode="connect")
			$command+=" connect"
			$command+=" --host "+cs._CLI.new().quote(String(This.options.host))
			$command+=" --port "+cs._CLI.new().quote(String(This.options.port))
			If (Value type(This.options.tlsCert)=Is text)
				$command+=" --tls-cert "+cs._CLI.new().quote(This.options.tlsCert)
				$command+=" --tls-key "+cs._CLI.new().quote(This.options.tlsKey)
			End if
			If (Value type(This.options.tlsCA)=Is text)
				$command+=" --tls-ca "+cs._CLI.new().quote(This.options.tlsCA)
			End if
	End case

Function _finish()
	If (This.finalized)
		return
	End if
	This.finalized:=True
	_MLLPWorker("release"; This.state)
	Use (This.state)
		If (This.state.status#"failed")
			This.state.status:="stopped"
		End if
		This.state.address:=""
		This.state.finished:=True
	End use
	This.worker:=Null
	This.buffer:=""
	This._notify(This.state.status)
	This.event:=Null

Function _fail($message : Text)
	If (This.state.finished)
		return
	End if
	Use (This.state)
		This.state.status:="failed"
		This.state.error:=$message
		This.state.address:=""
	End use
	This.closing:=True
	If (This.worker#Null)
		If (Not(This.state.stopRequested))
			Use (This.state)
				This.state.stopRequested:=True
			End use
		End if
		This.worker.closeInput()
	Else
		This._finish()
	End if

Function _write($frame : Object)
	var $previous : Text
	var CLI_LastErrors : Collection
	$previous:=Method called on error(ek local)
	CLI_LastErrors:=Null
	ON ERR CALL("_CaptureError"; ek local)
	This.worker.postMessage(JSON Stringify($frame)+Char(10))
	ON ERR CALL($previous; ek local)
	If (CLI_LastErrors#Null)
		CLI_LastErrors:=Null
		This._fail("MLLP stdin write failed")
	End if

Function _notify($kind : Text; $extra : Object)
	var $status : Object
	var $key : Text
	$status:=New object(\
		"kind"; $kind; \
		"status"; This.state.status; \
		"address"; This.state.address; \
		"error"; This.state.error; \
		"epoch"; This.state.epoch; \
		"restarts"; Num(This.state.restarts); \
		"finished"; This.state.finished)
	If ($extra#Null)
		For each ($key; OB Keys($extra))
			$status[$key]:=$extra[$key]
		End for each
	End if
	CALL WORKER(This.callbackWorker; "_MLLPCallbacks"; "status"; This.baseEpoch; $status)

// --- Restart helpers ---

Function _exitReason($exitCode : Variant; $ready : Boolean; $hung : Boolean)->$reason : Text
	$reason:=""
	Case of
		: ($hung)
			$reason:="unresponsive"
		: (Not($ready))
			// Startup failure — configuration problem; never loop.
		: ((Value type($exitCode)#Is real) & (Value type($exitCode)#Is longint))
			$reason:="crashed"
		: ($exitCode=2)
			// CLI's own protocol error; do not restart.
		Else
			$reason:="exited"
	End case

Function _scheduleRestart($reason : Text)->$result : Object
	var $now : Real
	var $time : Real
	var $recent : Collection
	var $delay : Integer
	$result:=New object("scheduled"; False; "limited"; False)
	If ((This.restartPolicy=Null) | (This.restartPolicy.max=0))
		return
	End if
	$now:=Milliseconds
	$recent:=New collection
	For each ($time; This.restartTimes)
		If ($time>($now-(This.restartPolicy.windowSeconds*1000)))
			$recent.push($time)
		End if
	End for each
	This.restartTimes:=$recent
	If (This.restartTimes.length>=This.restartPolicy.max)
		$result.limited:=True
		return
	End if
	$delay:=This._restartDelay(This.restartTimes.length; This.restartPolicy.initialDelayMs)
	This.restartTimes.push($now)
	This.buffer:=""
	This.sequence:=0
	This.ready:=False
	This.hung:=False
	This.restartPending:=True
	This.restartAt:=$now+$delay
	Use (This.state)
		This.state.status:="restarting"
		This.state.address:=""
		This.state.restarts:=This.state.restarts+1
		This.state.lastRestartReason:=$reason
	End use
	This._notify("restarting"; New object("reason"; $reason; "attempt"; This.restartTimes.length; "delayMs"; $delay))
	$result.scheduled:=True

Function _restartDelay($count : Integer; $initialMs : Integer)->$delay : Integer
	var $i : Integer
	$delay:=$initialMs
	For ($i; 1; $count)
		$delay:=$delay*2
		If ($delay>=60000)
			$delay:=60000
			return
		End if
	End for

Function _parsRestartPolicy($value : Variant)->$result : Object
	var $key : Text
	var $limits; $policy : Object
	$policy:=New object("max"; 5; "windowSeconds"; 600; "initialDelayMs"; 1000; "livenessSeconds"; 60)
	$result:=New object("ok"; True; "policy"; $policy)
	If (Value type($value)=Is undefined)
		return
	End if
	If (Value type($value)#Is object)
		return New object("ok"; False; "error"; "restart must be an object")
	End if
	$limits:=New object(\
		"max"; New collection(0; 10); \
		"windowSeconds"; New collection(60; 3600); \
		"initialDelayMs"; New collection(250; 10000); \
		"livenessSeconds"; New collection(15; 300))
	For each ($key; OB Keys($value))
		If (Value type($limits[$key])#Is collection)
			return New object("ok"; False; "error"; "Unknown restart key: "+$key)
		End if
		If ((Value type($value[$key])#Is real) & (Value type($value[$key])#Is longint))
			return New object("ok"; False; "error"; "restart."+$key+" must be a number")
		End if
		If ((Int($value[$key])#$value[$key]) | ($value[$key]<$limits[$key][0]) | ($value[$key]>$limits[$key][1]))
			return New object("ok"; False; "error"; "restart."+$key+" out of range "+String($limits[$key][0])+".."+String($limits[$key][1]))
		End if
		$policy[$key]:=$value[$key]
	End for each
	$result:=New object("ok"; True; "policy"; $policy)
