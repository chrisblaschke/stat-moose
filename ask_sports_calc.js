// The same scoring code as the browser. No network, DOM or dynamic query code.
'use strict';
const fs=require('fs'),vm=require('vm'),path=require('path');
const read=file=>fs.readFileSync(path.join(__dirname,'static',file),'utf8');
const app=read('app.js');
const measure=vm.runInNewContext(app.slice(0,app.lastIndexOf('\n$(\'#cls\')'))+'\n'+read('sports.js')+'\nsports.measure',{});
const input=JSON.parse(fs.readFileSync(0,'utf8'));
process.stdout.write(JSON.stringify(input.map(measure)));
