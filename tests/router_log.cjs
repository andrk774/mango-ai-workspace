"use strict";
const assert=require("node:assert/strict");
const fs=require("node:fs");
const vm=require("node:vm");
const watch=vm.runInNewContext(
  fs.readFileSync(__dirname+"/../public/router-log.js","utf8")+"\nRouterLog"
);
const row={bench:"a".repeat(32),boot:"b".repeat(32),time:30000,uptime:6000,
  path:"main",primary:"wan",spare:"reserve",ifIndex:3,freeKiB:7000,rx:300,tx:50};
const rows=(...data)=>data.map(x=>JSON.stringify({...row,...x})).join("\n");
const parsed=watch.parse(rows({},{time:30061,uptime:6060},
  {time:30121,uptime:6140},{time:30241,uptime:1,boot:"c".repeat(32),path:"none"}));
assert.equal(parsed.exported.gaps.length,1);
assert.equal(parsed.exported.gaps[0].from,181);
assert.equal(parsed.rows[2].clockAdjustment,true);
assert.equal(parsed.rows[3].restart,true);
assert.equal(parsed.firstOutage,241);
assert(!JSON.stringify(parsed.exported).includes("30000"));
assert(!JSON.stringify(parsed.exported).includes(row.bench));
assert(!JSON.stringify(parsed.exported).includes("wan"));
const summary=watch.parse('{"Complete":false,"PartialTail":true,"MissingSeconds":0,"Bench":"private"}');
assert.equal(summary.exported.coverage,"пробелы");
assert(!JSON.stringify(summary.exported).includes("private"));
assert.equal(watch.parse(rows({path:"future"})).rows[0].label,null);
for(const input of [rows({},{time:30011,bench:"c".repeat(32)}), rows({restart:"false"}),
                    rows({time:0}), rows({uptime:-1}), rows({noCounters:true}),
                    rows({},{time:29999}),rows({device:{text:"unsafe"}})]){
  assert.throws(()=>watch.parse(input));
}
console.log("PASS Router watch, jitter, clocks, disconnects and data minimization");
