const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const {navigateWithRedirect}=require('../browser/navigation.cjs');
const target='https://account.youzan.com/login/fill';
const options={waitUntil:'domcontentloaded',timeout:30000};
const expected=url=>url.origin==='https://www.youzan.com'&&url.pathname.startsWith('/v4/');

test('normal navigation is issued exactly once without additional waits',async()=>{
 let calls=0;
 await navigateWithRedirect({goto:async(url,opts)=>{calls++;assert.equal(url,target);assert.deepEqual(opts,options);},
  waitForURL:async()=>assert.fail('normal navigation must not add a wait')},target,options,expected);
 assert.equal(calls,1);
});
for(const reason of ['page.goto: net::ERR_ABORTED','page.goto: Navigation is interrupted by another navigation']){
 test(reason+' waits for the same protected destination without resubmitting',async()=>{
  let calls=0,waits=0;
  await navigateWithRedirect({goto:async()=>{calls++;throw Error(reason);},waitForURL:async(predicate,opts)=>{
   waits++;assert.deepEqual(opts,options);
   assert.equal(predicate(new URL('https://www.youzan.com/v4/shop/shop-list')),true);
   assert.equal(predicate(new URL('https://account.youzan.com/login')),false);
   assert.equal(predicate(new URL('https://www.youzan.com.other.invalid/v4/shop/shop-list')),false);
  }},target,options,expected);
  assert.equal(calls,1);assert.equal(waits,1);
 });
}
test('an unrelated network error remains an error',async()=>{
 const error=Error('page.goto: net::ERR_CONNECTION_REFUSED');
 await assert.rejects(navigateWithRedirect({goto:async()=>{throw error;},
  waitForURL:async()=>assert.fail('must not swallow network errors')},target,options,expected),e=>e===error);
});
test('interrupted navigation is not success if the expected landing never arrives',async()=>{
 const timeout=Error('expected destination did not arrive');
 await assert.rejects(navigateWithRedirect({goto:async()=>{throw Error('net::ERR_ABORTED');},
  waitForURL:async()=>{throw timeout;}},target,options,expected),e=>e===timeout);
});

function finishFixture(){
 const source=fs.readFileSync(path.join(__dirname,'../../session_research/youzan-login.cjs'),'utf8');
 const functionSource=source.slice(source.indexOf('async function finish('),source.indexOf('\n(async () => {',source.indexOf('async function finish(')));
 const saved=[];
 const sandbox={report:{},interactive:false,stage:'',message:String,navigateWithRedirect,
  saveAuthenticatedState:async(page,result)=>saved.push(result)};
 vm.createContext(sandbox);vm.runInContext(functionSource,sandbox);
 return {sandbox,saved};
}
test('existing success confirmation recovers the race and saves once',async()=>{
 const {sandbox,saved}=finishFixture();let calls=0;
 await sandbox.finish({goto:async()=>{calls++;throw Error('page.goto: Navigation is interrupted by another navigation');},
  waitForURL:async predicate=>assert.equal(predicate(new URL('https://www.youzan.com/v4/shop/shop-list')),true)}, {code:0});
 assert.equal(calls,1);assert.deepEqual(saved,['login_success_sid_saved']);
});
test('a rejected login response never enters navigation recovery or saves a session',async()=>{
 const {sandbox,saved}=finishFixture();
 await sandbox.finish({goto:async()=>assert.fail('must not navigate')},{code:12345});
 assert.equal(sandbox.report.result,'login_rejected');assert.deepEqual(saved,[]);
});
test('native navigation success preserves the existing flow',async()=>{
 const {sandbox,saved}=finishFixture();let waits=0;
 await sandbox.finish({goto:async()=>assert.fail('must not add a navigation'),waitForURL:async()=>{waits++;}},
  {code:0},{nativeNavigation:true});
 assert.equal(waits,1);assert.deepEqual(saved,['login_success_sid_saved']);
});
