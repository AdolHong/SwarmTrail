/** Runs only on the owner's machine. Makes the signing key and signs grants with Node's own Ed25519.
 * The private key stays in the file named by the caller. It is never printed, passed as an argument or sent. */
import {createHash,createPrivateKey,createPublicKey,generateKeyPairSync,sign,verify} from 'node:crypto'
import {lstatSync,readFileSync,writeFileSync} from 'node:fs'

const b64=x=>Buffer.from(x).toString('base64url')
function open(file) {
  const info=lstatSync(file)
  if(!info.isFile() || (info.mode&0o777)!==0o600 || info.uid!==process.getuid()) throw Error()
  const key=createPrivateKey(readFileSync(file))
  if(key.asymmetricKeyType!=='ed25519') throw Error()
  const pub=createPublicKey(key).export({format:'jwk'}).x
  return {key,pub,kid:createHash('sha256').update(Buffer.from(pub,'base64url')).digest('base64url')}
}
try {
  const [action,file]=process.argv.slice(2)
  if(action==='verify') {
    const {pub,kid,grants}=JSON.parse(readFileSync(0,'utf8'))
    const key=createPublicKey({key:{kty:'OKP',crv:'Ed25519',x:pub},format:'jwk'})
    const head=b64(JSON.stringify({alg:'EdDSA',typ:'st-grant+jwt',kid}))
    const valid=createHash('sha256').update(Buffer.from(pub,'base64url')).digest('base64url')===kid &&
      grants.every(text=>{
        const [h,p,s]=text.split('.')
        const signature=Buffer.from(s,'base64url')
        return h===head && b64(signature)===s && verify(null,Buffer.from(h+'.'+p),key,signature)
      })
    console.log(JSON.stringify({valid}))
  } else {
    if(action==='make') writeFileSync(file,generateKeyPairSync('ed25519').privateKey.export({type:'pkcs8',format:'pem'}),{flag:'wx',mode:0o600,flush:true})
    const {key,pub,kid}=open(file)
    if(action==='sign') {
      const head=b64(JSON.stringify({alg:'EdDSA',typ:'st-grant+jwt',kid}))
      const grants=JSON.parse(readFileSync(0,'utf8')).map(claims=>{
        const text=head+'.'+b64(JSON.stringify(claims))
        return text+'.'+b64(sign(null,Buffer.from(text),key))
      })
      console.log(JSON.stringify({kid,grants}))
    } else if(action==='make' || action==='show') console.log(JSON.stringify({pub,kid}))
    else throw Error()
  }
} catch { process.exitCode=1 }
