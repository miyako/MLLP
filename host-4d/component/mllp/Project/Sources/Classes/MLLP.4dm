// MLLP — public entry point for the mllp component.
//
// Usage:
//
//   // Start an inbound listener:
//   var $server : cs.MLLP.Server
//   $server:=cs.MLLP.Server.new()
//   var $state : Object
//   $state:=$server.listen(New object("bind"; "127.0.0.1:2575"); \
//       New object("onMessage"; Formula(My_onMessage($1)); "onStatus"; Formula(My_onStatus($1))))
//
//   // In your onMessage callback (runs on MLLP.callbacks.<epoch>):
//   //   $1 is the canonical HL7 JSON message object (Protocol 1 "message" kind)
//   //   After durable persistence, call:
//   $server.ack($1.id; "AA")
//
//   // Start an outbound connection:
//   var $client : cs.MLLP.Client
//   $client:=cs.MLLP.Client.new()
//   $state:=$client.connect(New object("host"; "192.168.1.100"; "port"; "2575"); \
//       New object("onStatus"; Formula(My_onStatus($1)); "onAck"; Formula(My_onAck($1))))
//   $client.send(Generate UUID; $rawHL7)
//
//   // Graceful stop:
//   $server.stop()   // or $client.stop()

// MLLP is a namespace class — it has no instances and no constructor.
// cs.MLLP.Server and cs.MLLP.Client are standalone classes.
