//%attributes = {"invisible":true}
// Smoke — exercises the MLLP component from a real 4D host using free tool4d.
//
// Writes a machine-readable report to the status file given in the request.
// scripts/test_4d.py validates it: every case must carry passed:true.
// Covered: one-shot version, CLI argument contract, process argument round
// trips through the probe binary, and a full async server/client MLLP round
// trip with the persistence-before-ACK flow and graceful shutdown.
var $ignored : Integer
var $parameter; $text : Text
var $request; $report; $result; $parsed : Object
var $requestFile; $statusFile; $probeFile : 4D.File
var Host_TestStatusFile : 4D.File
var Host_TestReport : Object
var $previousHandler : Text
var $server; $client : Object
var $serverState; $clientState : Object
var $event; $clientEvent : Object
var $names : Collection
var $deadline : Real
var $done; $gotMessage; $gotAck : Boolean
var $passed : Boolean

$ignored:=Get database parameter(User param value; $parameter)
$requestFile:=File($parameter; fk posix path)
$request:=JSON Parse($requestFile.getText())
$statusFile:=File($request.status; fk posix path)
$statusFile.setText("{\"success\":false,\"phase\":\"starting\"}")
$report:=New object("success"; True; "finished"; False; "phase"; "starting"; "cases"; New collection)
Host_TestStatusFile:=$statusFile
Host_TestReport:=$report
$previousHandler:=Method called on error(ek local)
ON ERR CALL("HostFailure"; ek local)

// Shared state for async callbacks (they run on other worker processes);
// interprocess variables are readable from every process.
<>smokeMessageReceived:=False
<>smokeMessageId:=""
<>smokeMessageControlId:=""
<>smokeAckReceived:=False
<>smokeAckCode:=""
<>smokeAckControlId:=""
<>smokeLastStatus:=""
<>smokeCbLog:=""

$server:=cs.MLLP.MLLPServer.new()
<>smokeServer:=$server

// --- 1. one-shot version command
$report.phase:="version"
$statusFile.setText(JSON Stringify($report))
$result:=$server.version()
$passed:=($result.ok) & ($result.protocol=1) & ($result.version=$request.version)
$report.cases.push(New object("case"; "version"; "passed"; $passed; \
	"protocol"; $result.protocol; "version"; $result.version))
If (Not($passed))
	$report.success:=False
End if

// --- 2. CLI argument contract
$report.phase:="cli arguments"
$statusFile.setText(JSON Stringify($report))
var $cli : cs.MLLP._CLI
$cli:=cs.MLLP._CLI.new()
$report.compiled:=$cli.compiled
If ($request.expectCompiled & Not($report.compiled))
	$report.success:=False
End if

$result:=$cli.execute(New collection("unexpected-verb"))
$parsed:=Null
$passed:=False
If (Not($result.ok) & ($result.exitCode=2))
	$parsed:=JSON Parse($result.stderr)
	If ($parsed#Null)
		// The CLI reports errors as flat {"code":"startup_error",...} JSON.
		$passed:=($parsed.code="startup_error") & (Position("usage: mllp"; $parsed.message)>0)
	End if
End if
$report.cases.push(New object("case"; "invalid_arguments"; "passed"; $passed))
If (Not($passed))
	$report.success:=False
End if

$result:=$cli.execute(New collection(Char(0)))
$passed:=(Not($result.ok)) & ($result.error.code="invalid_argument")
$report.cases.push(New object("case"; "nul_argument"; "passed"; $passed))
If (Not($passed))
	$report.success:=False
End if

$result:=$cli.execute(New collection(123))
$passed:=(Not($result.ok)) & ($result.error.code="invalid_argument")
$report.cases.push(New object("case"; "numeric_argument"; "passed"; $passed))
If (Not($passed))
	$report.success:=False
End if

// --- 3. process argument round trips through the probe binary
$report.phase:="argument round trips"
$statusFile.setText(JSON Stringify($report))
$probeFile:=File($request.probe; fk posix path)
$names:=New collection("" ; "path with spaces" ; "quote \" and \\ slash" ; "trailing\\" ; "line\nbreak" ; "日本語" ; "$() ; & % !")
var $worker : 4D.SystemWorker
For each ($text; $names)
	$report.phase:="round trip: "+$text
	$statusFile.setText(JSON Stringify($report))
	// Spawn the probe binary directly; SystemWorker argument fidelity is the
	// surface under test (spaces, quotes, slashes, unicode, shell metacharacters).
	$command:=$cli.quote($probeFile.path)+" "+$cli.quote($text)+" "+$cli.quote($parameter)+" "+$cli.quote($requestFile.parent.path)
	$worker:=4D.SystemWorker.new($command; New object("dataType"; "text"; "encoding"; "UTF-8"; "hideWindow"; True; "timeout"; 30))
	$passed:=False
	If ($worker#Null)
		$worker.wait()
		If (($worker.exitCode=0) & ($worker.responseError="probe diagnostic\n"))
			$parsed:=JSON Parse($worker.response)
			If ($parsed#Null)
				$passed:=($parsed.arguments.length=3) & ($parsed.arguments[0]=$text) & ($parsed.arguments[1]=$parameter)
			End if
		End if
	End if
	$report.cases.push(New object("case"; "round_trip"; "passed"; $passed; "argument"; $text))
	If (Not($passed))
		$report.success:=False
	End if
End for each

// --- 4. async server/client MLLP round trip
$report.phase:="mllp round trip"
$statusFile.setText(JSON Stringify($report))
$event:=New object(\
	"onMessage"; Formula(Smoke_onMessage($1)); \
	"onStatus"; Formula(Smoke_onStatus($1)); \
	"onError"; Formula(Smoke_onStatus($1)))
$serverState:=$server.listen(New object("bind"; "127.0.0.1:"+String($request.port)); $event)
$deadline:=Milliseconds+30000
$done:=False
While ((Milliseconds<$deadline) & Not($done))
	If ($serverState.status="running")
		$done:=True
	End if
	If (Not($done))
		DELAY PROCESS(Current process; 10)
	End if
End while
If ($serverState.status#"running")
	$report.success:=False
	$report.error:="server did not become running: "+String($serverState.status)+" "+String($serverState.error)
End if

If ($report.success)
	$client:=cs.MLLP.MLLPClient.new()
	$clientEvent:=New object(\
		"onStatus"; Formula(Smoke_onStatus($1)); \
		"onAck"; Formula(Smoke_onAck($1)); \
		"onError"; Formula(Smoke_onStatus($1)))
	$clientState:=$client.connect(New object("host"; "127.0.0.1"; "port"; String($request.port)); $clientEvent)
	$deadline:=Milliseconds+30000
	$done:=False
	While ((Milliseconds<$deadline) & Not($done))
		If ($clientState.status="running")
			$done:=True
		End if
		If (Not($done))
			DELAY PROCESS(Current process; 10)
		End if
	End while
	If ($clientState.status#"running")
		$report.success:=False
		$report.error:="client did not become running: "+String($clientState.status)+" "+String($clientState.error)
	End if

	$client.send("smoke-1"; "MSH|^~\\&|SENDING|FAC|RECEIVING|FAC|20260101120000||ADT^A01|MSG00001|P|2.5.1\rEVN|A01|20260101120000\rPID|1||12345^^^HOSP^MR||DOE^JOHN")

	$deadline:=Milliseconds+30000
	$done:=False
	While ((Milliseconds<$deadline) & Not($done))
		$gotMessage:=<>smokeMessageReceived
		$gotAck:=<>smokeAckReceived
		If ($gotMessage & $gotAck)
			$done:=True
		End if
		If (Not($done))
			DELAY PROCESS(Current process; 10)
		End if
	End while

	$passed:=($gotMessage) & (<>smokeMessageControlId="MSG00001")
	$report.cases.push(New object("case"; "message_received"; "passed"; $passed; \
		"controlId"; <>smokeMessageControlId))
	If (Not($passed))
		$report.success:=False
	End if
	$passed:=($gotAck) & (<>smokeAckCode="AA") & (<>smokeAckControlId="MSG00001")
	$report.cases.push(New object("case"; "remote_ack"; "passed"; $passed; \
		"ackCode"; <>smokeAckCode; "controlId"; <>smokeAckControlId))
	If (Not($passed))
		$report.success:=False
	End if

	// Graceful stop on both directions.
	$client.stop()
	$server.stop()
	$deadline:=Milliseconds+30000
	$done:=False
	While ((Milliseconds<$deadline) & Not($done))
		If (($clientState.finished) & ($serverState.finished))
			$done:=True
		End if
		If (Not($done))
			DELAY PROCESS(Current process; 10)
		End if
	End while
	$passed:=($clientState.finished) & ($serverState.finished)
	$report.cases.push(New object("case"; "graceful_stop"; "passed"; $passed))
	If (Not($passed))
		$report.success:=False
	End if
End if

$report.phase:="complete"
$report.lastStatus:=<>smokeLastStatus
$report.msgFlag:=<>smokeMessageReceived
$report.ackFlag:=<>smokeAckReceived
$report.finished:=True
$statusFile.setText(JSON Stringify($report))
ON ERR CALL($previousHandler; ek local)
QUIT 4D
