// Run once on your own machine: `npm run keys`.
const { publicKey, privateKey } = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
const b64 = async (fmt, key) => Buffer.from(await crypto.subtle.exportKey(fmt, key)).toString("base64");
console.log("Worker secret  SIGNING_KEY             =", await b64("pkcs8", privateKey));
console.log("Website env    BANK_WEBHOOK_PUBLIC_KEY =", await b64("spki", publicKey));
