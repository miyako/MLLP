//%attributes = {"invisible":true}
// Smoke_onStatus — status/error callback: keep the latest payload for diagnosis.
// Runs on MLLP.callbacks.<epoch>.
#DECLARE($payload : Object)

If ($payload=Null)
	return
End if
<>smokeLastStatus:=JSON Stringify($payload)
