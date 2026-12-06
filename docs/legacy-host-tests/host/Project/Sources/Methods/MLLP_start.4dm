//%attributes = {"invisible":false,"preemptive":"capable"}
// MLLP_start — starts the MLLP listener and stores the server reference in Storage.
//
// Call from onStartup or from a supervisor method.
// Returns the state object for the caller to monitor.
//
// Options can be extended with TLS fields for production:
//   options.tlsCert = "/path/to/server.crt"
//   options.tlsKey  = "/path/to/server.key"
//   options.tlsCA   = "/path/to/ca.crt"       // for mTLS

#DECLARE->$state : Object

var $server : cs.MLLPServer
var $options; $event : Object
var $shared : Object

// Build options.
$options:=New object("bind"; "127.0.0.1:2575")

// Build event callbacks.
$event:=New object(\
	"onMessage"; Formula(MLLP_onMessage($1)); \
	"onStatus"; Formula(MLLP_onStatus($1)); \
	"onError"; Formula(MLLP_onStatus($1)))

// Create the server and start listening.
$server:=cs.MLLPServer.new()
$state:=$server.listen($options; $event)

// Store in Storage so callbacks can retrieve the server reference.
Use (Storage)
	If (Value type(Storage.mllp)=Is undefined)
		Storage.mllp:=New shared object
	End if
	Use (Storage.mllp)
		Storage.mllp.server:=$server
		Storage.mllp.state:=$state
	End use
End use
