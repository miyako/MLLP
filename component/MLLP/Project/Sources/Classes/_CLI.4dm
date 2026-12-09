// _CLI — resolves the bundled mllp executable path and executes one-shot commands.
//
// Executable layout inside the component Resources/bin/:
//   Resources/bin/macOS/mllp          (macOS universal)
//   Resources/bin/Windows/mllp.exe    (Windows x64)
//
// This class is internal (underscore prefix). Host applications use cs.MLLP.Server
// and cs.MLLP.Client instead.

Class constructor
	// No instance state; all methods are pure or side-effect-free.

Function get compiled()->$compiled : Boolean
	$compiled:=Is compiled mode

// resolve returns {ok:true, file:4D.File} or {ok:false, error:{code,message}}.
Function resolve()->$result : Object
	var $name; $platform : Text
	var $file : 4D.File
	Case of
		: (Is macOS)
			$platform:="macOS"
			$name:="mllp"
		: (Is Windows)
			$platform:="Windows"
			$name:="mllp.exe"
		Else
			return New object("ok"; False; "error"; New object("code"; "unsupported_platform"; "message"; "Only macOS and Windows are supported"))
	End case
	$file:=Folder("/RESOURCES").folder("bin").folder($platform).file($name)
	If (Not($file.exists))
		return New object("ok"; False; "error"; New object("code"; "missing_executable"; "message"; "Bundled CLI not found: "+$file.path))
	End if
	// Convert the symbolic /RESOURCES path into a concrete file whose .path
	// is an absolute POSIX path SystemWorker can execute.
	$file:=File($file.platformPath; fk platform path)
	$result:=New object("ok"; True; "file"; $file)

// execute runs a one-shot CLI command and returns stdout/stderr/exitCode.
// $arguments is a Collection of Text values appended after the executable path.
Function execute($arguments : Collection)->$result : Object
	var $resolved : Object
	var $command; $arg : Text
	var $value : Variant
	var $worker : 4D.SystemWorker
	var $previous : Text
	var CLI_LastErrors : Collection
	If ($arguments=Null)
		return New object("ok"; False; "error"; New object("code"; "invalid_argument"; "message"; "Arguments collection is required"))
	End if
	$resolved:=This.resolve()
	If (Not($resolved.ok))
		return $resolved
	End if
	$command:=This.quote($resolved.file.path)
	For each ($value; $arguments)
		If (Value type($value)#Is text)
			return New object("ok"; False; "error"; New object("code"; "invalid_argument"; "message"; "Arguments must be Text"))
		End if
		If (Position(Char(0); $value; *)>0)
			return New object("ok"; False; "error"; New object("code"; "invalid_argument"; "message"; "NUL is not permitted in arguments"))
		End if
		$command+=" "+This.quote($value)
	End for each
	$previous:=Method called on error(ek local)
	CLI_LastErrors:=Null
	ON ERR CALL("_CaptureError"; ek local)
	$worker:=4D.SystemWorker.new($command; New object("dataType"; "text"; "encoding"; "UTF-8"; "hideWindow"; True; "timeout"; 30; "currentDirectory"; $resolved.file.parent))
	ON ERR CALL($previous; ek local)
	If (($worker=Null) | (CLI_LastErrors#Null))
		CLI_LastErrors:=Null
		return New object("ok"; False; "error"; New object("code"; "launch_failed"; "message"; "SystemWorker could not be created"))
	End if
	$worker.closeInput()
	$worker.wait()
	$result:=New object("ok"; False; "stdout"; $worker.response; "stderr"; $worker.responseError; "exitCode"; $worker.exitCode)
	Case of
		: ($worker.errors#Null)
			$result.error:=New object("code"; "process_error"; "message"; "SystemWorker failed"; "details"; $worker.errors)
		: ($worker.exitCode=Null)
			$result.error:=New object("code"; "process_terminated"; "message"; "Process did not exit normally")
		: ($worker.exitCode#0)
			$result.error:=New object("code"; "cli_error"; "message"; $worker.responseError; "exitCode"; $worker.exitCode)
		Else
			$result.ok:=True
	End case

// quote wraps a single argument in double quotes with proper escaping.
// Matches the _Process.quote logic from miyako/dashboard verbatim.
Function quote($argument : Text)->$quoted : Text
	var $i; $slashes; $j : Integer
	var $character : Text
	$quoted:="\""
	$slashes:=0
	For ($i; 1; Length($argument))
		$character:=Substring($argument; $i; 1)
		If (Is Windows)
			Case of
				: ($character="\\")
					$slashes+=1
				: ($character="\"")
					For ($j; 1; (2*$slashes)+1)
						$quoted+="\\"
					End for
					$quoted+="\""
					$slashes:=0
				Else
					For ($j; 1; $slashes)
						$quoted+="\\"
					End for
					$quoted+=$character
					$slashes:=0
			End case
		Else
			If (($character="\\") | ($character="\""))
				$quoted+="\\"
			End if
			$quoted+=$character
		End if
	End for
	For ($j; 1; 2*$slashes)
		$quoted+="\\"
	End for
	$quoted+="\""
