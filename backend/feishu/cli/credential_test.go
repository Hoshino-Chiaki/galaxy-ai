package main

import (
 "context"
 "testing"
 "github.com/larksuite/cli/extension/credential"
)

func TestPrivateProviderNeverMixesApplicationAndEmployeeTokens(t *testing.T) {
 for _,identity:=range []string{"user","application"} {
  p:=&provider{value:frame{AppID:"cli_test",AccessToken:"private-token",Identity:identity}}
  account,err:=p.ResolveAccount(context.Background());if err!=nil {t.Fatal(err)}
  want:=credential.TokenTypeUAT;other:=credential.TokenTypeTAT
  if identity=="application" {
   want,other=other,want
   if account.DefaultAs!=credential.IdentityBot || account.SupportedIdentities!=credential.SupportsBot {t.Fatal("application identity not isolated")}
  } else if account.DefaultAs!=credential.IdentityUser || account.SupportedIdentities!=credential.SupportsUser {t.Fatal("employee identity not isolated")}
  token,err:=p.ResolveToken(context.Background(),credential.TokenSpec{Type:want,AppID:"cli_test"})
  if err!=nil || token.Value!="private-token" {t.Fatal("expected identity rejected")}
  if _,err=p.ResolveToken(context.Background(),credential.TokenSpec{Type:other,AppID:"cli_test"});err==nil {t.Fatal("wrong token type accepted")}
  if _,err=p.ResolveToken(context.Background(),credential.TokenSpec{Type:want,AppID:"another_app"});err==nil {t.Fatal("another application accepted")}
 }
}

func TestMeetingIdentityRoutes(t *testing.T) {
 for _,path:=range []string{"vc/+meeting-join","vc/+meeting-leave","attendance/user_tasks/query"} {
  if !identityAllowed(path,"application") || identityAllowed(path,"user") {t.Fatal("application-only route failed",path)}
 }
 if !identityAllowed("vc/+meeting-events","application") || !identityAllowed("vc/+meeting-events","user") {t.Fatal("events must support both verified identities")}
 for _,path:=range []string{"docs/+fetch","vc/+detail","vc/+meeting-invite"} {
  if identityAllowed(path,"application") {t.Fatal("application identity escaped to an unsupported route",path)}
 }
}
