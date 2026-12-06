//%attributes = {"invisible":true,"preemptive":"capable"}
// _MLLPWorker — the named worker process that owns one mllp CLI instance.
//
// All agent callbacks and control messages run on this worker.
// Worker name: "MLLP.workers.<baseEpoch>"
//
// Operations:
//   start    — creates the agent and launches the CLI
//   stop     — graceful shutdown
//   force    — immediate terminate
//   ack      — forward ACK decision to the agent
//   send     — forward outbound send request to the agent
//   ping     — send liveness ping
//   tick     — called by the watch worker every second
//   release  — called by the agent when it finishes; clears the singleton
//   active   — signals whether an agent is live (for terminate polling)

#DECLARE($operation : Text; $state : Object; $extra : Object; $signal : 4D.Signal)

var MLLP_Agent : cs._MLLPAgent
var MLLP_State : Object

Case of

	: ($operation="start")
		If (MLLP_State#Null)
			Use ($state)
				$state.status:="failed"
				$state.error:="An MLLP instance is already active on this worker"
				$state.finished:=True
			End use
			CALL WORKER("MLLP.callbacks."+$state.epoch; "_MLLPCallbacks"; "status"; $state.epoch; \
				New object("kind"; "failed"; "status"; "failed"; "error"; $state.error; "finished"; True))
		Else
			MLLP_State:=$state
			MLLP_Agent:=cs._MLLPAgent.new($extra.mode; $extra.options; $state; $extra.event)
			MLLP_Agent.launch()
		End if

	: ($operation="stop")
		If (MLLP_Agent#Null)
			Use ($state)
				$state.stopRequested:=True
			End use
			MLLP_Agent._stop()
		End if

	: ($operation="force")
		If (MLLP_Agent#Null)
			Use ($state)
				$state.stopRequested:=True
			End use
			MLLP_Agent._force()
		End if

	: ($operation="ack")
		// $extra: {id, ackCode, errorCode, errorText}
		If (MLLP_Agent#Null)
			MLLP_Agent.ack(String($extra.id); String($extra.ackCode); String($extra.errorCode); String($extra.errorText))
		End if

	: ($operation="send")
		// $extra: {id, raw}
		If (MLLP_Agent#Null)
			MLLP_Agent.send(String($extra.id); String($extra.raw))
		End if

	: ($operation="ping")
		If (MLLP_Agent#Null)
			MLLP_Agent.ping()
		End if

	: ($operation="tick")
		If (MLLP_Agent#Null)
			If (MLLP_Agent.baseEpoch=$state.epoch)
				MLLP_Agent.tick()
			End if
		End if

	: ($operation="release")
		If (MLLP_State#Null)
			If (MLLP_State.epoch=$state.epoch)
				MLLP_Agent:=Null
				MLLP_State:=Null
			End if
		End if

	: ($operation="active")
		If ($signal#Null)
			Use ($signal)
				$signal.active:=(MLLP_State#Null)
			End use
		End if

End case

If ($signal#Null)
	$signal.trigger()
End if
