"""Strict receipt families and isolated atomic customer/order acceptance."""

ENTITY_RECEIPT_SCHEMA = """
ALTER TABLE proof.command_receipt ALTER COLUMN object_id TYPE bigint, ALTER COLUMN revision DROP NOT NULL;
ALTER TABLE proof.command_audit ALTER COLUMN object_id TYPE bigint, ALTER COLUMN revision DROP NOT NULL;
CREATE FUNCTION proof.scalar_result_shape(p jsonb, object_id bigint, revision int) RETURNS bool
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT object_id BETWEEN 1 AND 999999999 AND revision BETWEEN 1 AND 1000000000
        AND p ?& ARRAY['object_id','revision','value']
        AND p-ARRAY['object_id','revision','value']='{}'::jsonb
        AND p->'object_id'=to_jsonb(object_id) AND p->'revision'=to_jsonb(revision)
        AND jsonb_typeof(p->'value')='number' AND p->>'value' ~ '^(0|[1-9][0-9]{0,8})$'
$$;
CREATE FUNCTION proof.mapping_result_shape(p jsonb, object_id bigint, revision int) RETURNS bool
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $$
    SELECT object_id>0 AND revision IS NULL
        AND p ?& ARRAY['client_uuid','server_id','server_uuid','kind']
        AND p-ARRAY['client_uuid','server_id','server_uuid','kind']='{}'::jsonb
        AND p->'server_id'=to_jsonb(object_id::text)
        AND jsonb_typeof(p->'client_uuid')='string' AND jsonb_typeof(p->'server_uuid')='string'
        AND p->>'client_uuid' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
        AND p->>'server_uuid' ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
        AND p->'kind' IN ('"customer"'::jsonb,'"order"'::jsonb)
$$;
CREATE FUNCTION proof.receipt_shape(body bytea, expected jsonb, object_id bigint, revision int)
RETURNS bool LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog, pg_temp AS $$
DECLARE text_body text; p jsonb;
BEGIN
    IF (octet_length(body) BETWEEN 1 AND 4096) IS NOT TRUE THEN RETURN false; END IF;
    text_body := convert_from(body,'UTF8');
    IF (text_body IS JSON OBJECT WITH UNIQUE KEYS) IS NOT TRUE THEN RETURN false; END IF;
    IF EXISTS(SELECT 1 FROM json_each(text_body::json) e WHERE e.key IN ('tenant','generation','epoch')
        AND e.value::text !~ '^[1-9][0-9]{0,8}$') THEN RETURN false; END IF;
    p := text_body::jsonb;
    IF p-ARRAY['schema','hash_profile','result'] IS DISTINCT FROM expected OR
        jsonb_typeof(p->'result') IS DISTINCT FROM 'object' THEN RETURN false; END IF;
    IF p->>'schema'='command-receipt-proof-v1' THEN
        IF EXISTS(SELECT 1 FROM json_each(text_body::json->'result') e
            WHERE e.value::text !~ '^(0|[1-9][0-9]{0,9})$') THEN RETURN false; END IF;
        RETURN p->'hash_profile'='"command-json-ascii-v1"'::jsonb
            AND proof.scalar_result_shape(p->'result',object_id,revision);
    ELSIF p->>'schema'='entity-mapping-receipt-proof-v1' THEN
        RETURN p->'hash_profile'='"entity-json-utf8-v1"'::jsonb
            AND proof.mapping_result_shape(p->'result',object_id,revision);
    END IF;
    RETURN false;
END $$;
REVOKE ALL ON FUNCTION proof.scalar_result_shape(jsonb,bigint,int) FROM PUBLIC;
REVOKE ALL ON FUNCTION proof.mapping_result_shape(jsonb,bigint,int) FROM PUBLIC;
REVOKE ALL ON FUNCTION proof.receipt_shape(bytea,jsonb,bigint,int) FROM PUBLIC;
ALTER TABLE proof.command_receipt ADD CONSTRAINT receipt_family_shape CHECK ((
    tenant_id BETWEEN 1 AND 999999999 AND generation BETWEEN 1 AND 999999999
    AND epoch BETWEEN 1 AND 999999999 AND octet_length(request_hash)=32
    AND actor IN ('writer_a','writer_b') AND workspace ~ '^[a-z0-9-]{1,80}$'
    AND operation::text ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'
    AND proof.receipt_shape(result,jsonb_build_object('tenant',tenant_id,'actor',actor,
        'workspace',workspace,'generation',generation,'epoch',epoch,'operation',operation,
        'request_hash',encode(request_hash,'hex'),'code','accepted'),object_id,revision)
) IS TRUE);
"""

# One atomic lock/mutation/receipt transaction; splitting would obscure the post-lock time boundary.
ENTITY_ACCEPTANCE_SCHEMA = """
REVOKE EXECUTE ON FUNCTION proof.create_identity_customer(uuid,text,text),proof.create_identity_order(uuid,uuid,int) FROM writer_a,writer_b;
CREATE FUNCTION proof.customer_predecessor(c jsonb) RETURNS bool LANGUAGE sql STABLE
SET search_path=pg_catalog,pg_temp AS $$
    SELECT EXISTS(SELECT 1 FROM proof.command_receipt r JOIN proof.identity_map m
        ON m.tenant_id=r.tenant_id AND m.client_uuid=(c->>'customer_client')::uuid AND m.kind='customer'
        WHERE r.tenant_id=(c->>'tenant')::int AND r.operation=(c->>'predecessor')::uuid
        AND r.actor=c->>'actor' AND r.workspace=c->>'workspace' AND r.generation=(c->>'generation')::int
        AND convert_from(r.result,'UTF8')::jsonb->>'schema'='entity-mapping-receipt-proof-v1'
        AND convert_from(r.result,'UTF8')::jsonb->'result'->>'kind'='customer'
        AND convert_from(r.result,'UTF8')::jsonb->'result'->'client_uuid'=c->'customer_client'
        AND convert_from(r.result,'UTF8')::jsonb->'result'->'server_id'=to_jsonb(m.server_id::text)
        AND convert_from(r.result,'UTF8')::jsonb->'result'->'server_uuid'=to_jsonb(m.server_uuid::text))
$$;
REVOKE ALL ON FUNCTION proof.customer_predecessor(jsonb) FROM PUBLIC;
CREATE FUNCTION proof.apply_entity(c jsonb) RETURNS bytea LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog,pg_temp AS $$
DECLARE tenant int:=proof.tenant(); op uuid; h bytea; mapped jsonb; response bytea; accepted timestamptz;
    authority proof.command_authority%ROWTYPE; saved proof.command_receipt%ROWTYPE;
BEGIN
    h:=sha256(proof.entity_bytes(c)); -- Exact shape/types and original UTF-8 bytes before hashing.
    IF (c->>'tenant')::int IS DISTINCT FROM tenant OR c->>'actor' IS DISTINCT FROM session_user
        THEN RAISE EXCEPTION 'Invalid entity scope'; END IF;
    op:=(c->>'operation')::uuid;
    SELECT * INTO STRICT authority FROM proof.command_authority WHERE tenant_id=tenant FOR UPDATE;
    IF authority.actor IS DISTINCT FROM session_user OR authority.workspace IS DISTINCT FROM c->>'workspace'
        OR authority.generation IS DISTINCT FROM (c->>'generation')::int OR NOT authority.allowed
        OR proof.server_time()>=authority.session_expires THEN RAISE EXCEPTION 'Current authority rejected'; END IF;
    SELECT * INTO saved FROM proof.command_receipt WHERE tenant_id=tenant AND operation=op;
    IF FOUND THEN
        IF saved.request_hash IS DISTINCT FROM h OR saved.actor IS DISTINCT FROM session_user
            OR saved.workspace IS DISTINCT FROM c->>'workspace' OR saved.generation IS DISTINCT FROM (c->>'generation')::int
            OR saved.epoch IS DISTINCT FROM (c->>'epoch')::int
            OR convert_from(saved.result,'UTF8')::jsonb->>'schema' IS DISTINCT FROM 'entity-mapping-receipt-proof-v1'
            THEN RAISE EXCEPTION 'Changed retry'; END IF;
        RETURN saved.result; -- Original receipt wins over deleted business rows, closure and expired admission.
    END IF;
    IF NOT authority.workspace_open THEN RAISE EXCEPTION 'Entity workspace closed'; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(tenant::text||':'||(c->>'client_uuid'),0));
    IF EXISTS(SELECT 1 FROM proof.identity_map WHERE tenant_id=tenant AND client_uuid=(c->>'client_uuid')::uuid)
        THEN RAISE EXCEPTION 'Client identity already bound'; END IF;
    IF c->>'kind'='customer' THEN
        mapped:=proof.create_identity_customer((c->>'client_uuid')::uuid,c->>'name',c->>'email');
    ELSE
        IF NOT proof.customer_predecessor(c) THEN RAISE EXCEPTION 'Accepted customer predecessor required'; END IF;
        mapped:=proof.create_identity_order((c->>'client_uuid')::uuid,(c->>'customer_client')::uuid,(c->>'value')::int);
    END IF;
    accepted:=proof.server_time(); -- After every advisory, unique-index and live-business lock.
    IF accepted>=authority.session_expires OR NOT proof.admission_valid(c,accepted)
        THEN RAISE EXCEPTION 'Expired entity admission'; END IF;
    mapped:=jsonb_set(mapped,'{server_id}',to_jsonb(mapped->>'server_id'));
    response:=convert_to(jsonb_build_object('schema','entity-mapping-receipt-proof-v1','tenant',tenant,
        'actor',session_user,'workspace',authority.workspace,'generation',authority.generation,
        'epoch',(c->>'epoch')::int,'operation',op,'hash_profile','entity-json-utf8-v1',
        'request_hash',encode(h,'hex'),'code','accepted','result',mapped)::text,'UTF8');
    INSERT INTO proof.command_audit VALUES(tenant,op,session_user,(mapped->>'server_id')::bigint,NULL);
    IF c->>'kind'='order' THEN
        INSERT INTO proof.command_intent VALUES(tenant,op,jsonb_build_object('kind','proof-order-effect',
            'object_id',mapped->>'server_id','server_uuid',mapped->>'server_uuid'),'blocked');
    END IF;
    INSERT INTO proof.command_receipt VALUES(tenant,op,h,session_user,authority.workspace,(c->>'epoch')::int,
        authority.generation,(mapped->>'server_id')::bigint,NULL,response,accepted);
    RETURN response;
END $$;
REVOKE ALL ON FUNCTION proof.apply_entity(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION proof.apply_entity(jsonb) TO writer_a,writer_b;
"""
