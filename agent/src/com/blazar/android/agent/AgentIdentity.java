package com.blazar.android.agent;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.MessageDigest;
import java.security.PrivateKey;
import java.security.PublicKey;
import java.security.Signature;
import java.security.spec.ECGenParameterSpec;
import java.nio.charset.StandardCharsets;

/** Device identity. Private signing key is never exported. */
public final class AgentIdentity {
    private static final String ALIAS="blazar-agent-device-v1";
    private static final String ORIGIN=PublicOrigin.VALUE;
    private final KeyStore store;
    public AgentIdentity() throws Exception {
        store=KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if(!store.containsAlias(ALIAS)){
            KeyPairGenerator g=KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC,"AndroidKeyStore");
            g.initialize(new KeyGenParameterSpec.Builder(ALIAS,KeyProperties.PURPOSE_SIGN|KeyProperties.PURPOSE_VERIFY)
                .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(false).build());
            g.generateKeyPair();
        }
    }
    private PublicKey publicKey() throws Exception {return store.getCertificate(ALIAS).getPublicKey();}
    private byte[] sign(byte[] message) throws Exception {
        Signature s=Signature.getInstance("SHA256withECDSA");
        s.initSign((PrivateKey)store.getKey(ALIAS,null));s.update(message);return s.sign();
    }
    private static String b64(byte[] b){return Base64.encodeToString(b,Base64.URL_SAFE|Base64.NO_WRAP|Base64.NO_PADDING);}
    private static String hex(byte[] b){StringBuilder s=new StringBuilder();for(byte v:b)s.append(String.format(java.util.Locale.ROOT,"%02x",v&255));return s.toString();}
    private static String digest(byte[] b)throws Exception{return hex(MessageDigest.getInstance("SHA-256").digest(b));}
    private static byte[] message(String kind,String... fields){
        StringBuilder b=new StringBuilder("BLAZAR-AGENT-V1\n").append(ORIGIN).append("\n").append(kind).append("\n");
        for(String field:fields)b.append(field).append("\n");
        return b.toString().getBytes(StandardCharsets.US_ASCII);
    }
    private static void check(String v){if(v==null||!v.matches("[A-Za-z0-9_-]{43}"))throw new IllegalArgumentException("Invalid credential");}
    public String publicEncoding()throws Exception{return b64(publicKey().getEncoded());}
    public String pairingProof(String code)throws Exception{
        check(code);return b64(sign(message("pair",digest(code.getBytes(StandardCharsets.US_ASCII)),digest(publicKey().getEncoded()))));
    }
    public String recoveryProof(String code)throws Exception{
        check(code);return b64(sign(message("recover",digest(code.getBytes(StandardCharsets.US_ASCII)),digest(publicKey().getEncoded()))));
    }
    public String heartbeatProof(String id,String nonce)throws Exception{
        check(id);check(nonce);return b64(sign(message("heartbeat",id,nonce)));
    }
    public String commandClaimProof(String id,String nonce)throws Exception{
        check(id);check(nonce);return b64(sign(message("command-claim",id,nonce)));
    }
    public String commandResultProof(String id,String job,byte[] payload)throws Exception{
        check(id);check(job);
        if(payload==null||payload.length>750000)throw new IllegalArgumentException("Payload size");
        return b64(sign(message("command-result",id,job,digest(payload))));
    }
    public boolean selfTest()throws Exception{
        byte[] random=new byte[32];new java.security.SecureRandom().nextBytes(random);
        byte[] data=message("self-test",b64(random));
        Signature verifier=Signature.getInstance("SHA256withECDSA");
        verifier.initVerify(publicKey());verifier.update(data);
        return verifier.verify(sign(data))&&store.getKey(ALIAS,null).getEncoded()==null;
    }
}
