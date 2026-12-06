//%attributes = {"invisible":true,"preemptive":"capable"}
// _MLLPWatch — drives the per-second tick for liveness, restart delay, and hung-process detection.
//
// Worker name: "MLLP.watch.<baseEpoch>"
// Started by _MLLPAgent.launch(); runs until the state is marked finished.

#DECLARE($state : Object)

If ($state=Null)
	return
End if

Repeat
	DELAY PROCESS(Current process; 6)  // ~1 second at 6 ticks
	If ($state.finished)
		return
	End if
	CALL WORKER("MLLP.workers."+$state.epoch; "_MLLPWorker"; "tick"; $state; Null; Null)
Until ($state.finished)
