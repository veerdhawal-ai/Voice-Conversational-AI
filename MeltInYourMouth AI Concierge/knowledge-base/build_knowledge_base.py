"""Build (or refresh) the AI Concierge's Bedrock Knowledge Base from the website text in website/.

Creates, or reuses if they already exist:
  1. S3 bucket            meltinyourmouth-concierge-kb-<account>      the website/*.txt pages
  2. S3 vector bucket     meltinyourmouth-concierge-vec-<account>     + index "website" (1024-dim, cosine)
  3. IAM role             MeltInYourMouthConciergeKBRole               read the pages, embed, write vectors
  4. Knowledge base       meltinyourmouth-concierge-kb                 Titan Text Embeddings v2, S3 Vectors storage
  5. Data source          website-pages                                S3, default chunking
Then runs an ingestion job and writes KB_ID to kb.env (git-ignored).

S3 Vectors is used instead of OpenSearch Serverless because OpenSearch Serverless bills a minimum compute
charge around the clock; S3 Vectors costs cents at this size.

    python3 fetch_website.py          # refresh website/ from the live site first
    python3 build_knowledge_base.py   # needs AWS credentials in the environment
"""
import json
import time
from pathlib import Path

import boto3

REGION = "us-east-1"
HERE = Path(__file__).resolve().parent
PAGES = HERE / "website"
EMBED_MODEL = "amazon.titan-embed-text-v2:0"
DIMENSION = 1024
KB_NAME = "meltinyourmouth-concierge-kb"
ROLE_NAME = "MeltInYourMouthConciergeKBRole"
INDEX_NAME = "website"
DS_NAME = "website-pages"

session = boto3.Session(region_name=REGION)
ACCOUNT = session.client("sts").get_caller_identity()["Account"]
DOCS_BUCKET = f"meltinyourmouth-concierge-kb-{ACCOUNT}"
VECTOR_BUCKET = f"meltinyourmouth-concierge-vec-{ACCOUNT}"
s3, s3v, iam, agent = (session.client(n) for n in ("s3", "s3vectors", "iam", "bedrock-agent"))


def step(msg):
    print(f"\n== {msg}", flush=True)


def docs_bucket() -> str:
    step(f"S3 bucket {DOCS_BUCKET}")
    try:
        s3.head_bucket(Bucket=DOCS_BUCKET)
        print("  exists")
    except s3.exceptions.ClientError:
        s3.create_bucket(Bucket=DOCS_BUCKET)
        s3.put_public_access_block(Bucket=DOCS_BUCKET, PublicAccessBlockConfiguration={
            "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
        print("  created (public access blocked)")
    pages = sorted(PAGES.glob("*.txt"))
    if not pages:
        raise SystemExit("website/ is empty; run fetch_website.py first")
    keep = {f"website/{p.name}" for p in pages}
    for p in pages:
        s3.upload_file(str(p), DOCS_BUCKET, f"website/{p.name}", ExtraArgs={"ContentType": "text/plain"})
    existing = s3.list_objects_v2(Bucket=DOCS_BUCKET, Prefix="website/").get("Contents", [])
    for obj in existing:  # remove pages that no longer exist on the site
        if obj["Key"] not in keep:
            s3.delete_object(Bucket=DOCS_BUCKET, Key=obj["Key"])
            print(f"  removed stale {obj['Key']}")
    print(f"  uploaded {len(pages)} pages")
    return f"arn:aws:s3:::{DOCS_BUCKET}"


def vector_index() -> str:
    step(f"S3 vector bucket {VECTOR_BUCKET}, index {INDEX_NAME}")
    try:
        s3v.get_vector_bucket(vectorBucketName=VECTOR_BUCKET)
        print("  vector bucket exists")
    except s3v.exceptions.NotFoundException:
        s3v.create_vector_bucket(vectorBucketName=VECTOR_BUCKET)
        print("  vector bucket created")
    try:
        idx = s3v.get_index(vectorBucketName=VECTOR_BUCKET, indexName=INDEX_NAME)["index"]
        print("  index exists")
    except s3v.exceptions.NotFoundException:
        s3v.create_index(
            vectorBucketName=VECTOR_BUCKET, indexName=INDEX_NAME, dataType="float32", dimension=DIMENSION,
            distanceMetric="cosine",
            # Bedrock stores chunk text and metadata here; they must not count against filterable metadata limits
            metadataConfiguration={"nonFilterableMetadataKeys": ["AMAZON_BEDROCK_TEXT", "AMAZON_BEDROCK_METADATA"]},
        )
        idx = s3v.get_index(vectorBucketName=VECTOR_BUCKET, indexName=INDEX_NAME)["index"]
        print("  index created")
    return idx["indexArn"]


def kb_role(docs_arn: str, index_arn: str) -> str:
    step(f"IAM role {ROLE_NAME}")
    trust = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow", "Principal": {"Service": "bedrock.amazonaws.com"}, "Action": "sts:AssumeRole",
        "Condition": {"StringEquals": {"aws:SourceAccount": ACCOUNT},
                      "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:knowledge-base/*"}}}]}
    policy = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": "bedrock:InvokeModel",
         "Resource": f"arn:aws:bedrock:{REGION}::foundation-model/{EMBED_MODEL}"},
        {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": docs_arn,
         "Condition": {"StringEquals": {"aws:ResourceAccount": ACCOUNT}}},
        {"Effect": "Allow", "Action": "s3:GetObject", "Resource": f"{docs_arn}/website/*",
         "Condition": {"StringEquals": {"aws:ResourceAccount": ACCOUNT}}},
        {"Effect": "Allow", "Action": ["s3vectors:PutVectors", "s3vectors:GetVectors", "s3vectors:DeleteVectors",
                                       "s3vectors:QueryVectors", "s3vectors:GetIndex"], "Resource": index_arn},
    ]}
    try:
        arn = iam.get_role(RoleName=ROLE_NAME)["Role"]["Arn"]
        iam.update_assume_role_policy(RoleName=ROLE_NAME, PolicyDocument=json.dumps(trust))
        print("  exists (trust policy refreshed)")
        fresh = False
    except iam.exceptions.NoSuchEntityException:
        arn = iam.create_role(RoleName=ROLE_NAME, AssumeRolePolicyDocument=json.dumps(trust),
                              Description="Bedrock KB role for the Melt In Your Mouth AI Concierge")["Role"]["Arn"]
        print("  created")
        fresh = True
    iam.put_role_policy(RoleName=ROLE_NAME, PolicyName="kb-access", PolicyDocument=json.dumps(policy))
    if fresh:
        print("  waiting 15 s for IAM propagation")
        time.sleep(15)
    return arn


STATE = HERE / "kb.env"  # remembers IDs between runs (listing knowledge bases may not be permitted)


def load_state() -> dict:
    state = {}
    if STATE.exists():
        for line in STATE.read_text().splitlines():
            if line.startswith("export ") and "=" in line:
                k, v = line[len("export "):].split("=", 1)
                state[k] = v
    return state


def save_state(**values) -> None:
    state = {**load_state(), **values}
    STATE.write_text("".join(f"export {k}={v}\n" for k, v in state.items()))


def knowledge_base(role_arn: str, index_arn: str) -> str:
    step(f"Knowledge base {KB_NAME}")
    if kb_id := load_state().get("KB_ID"):
        print(f"  exists: {kb_id} ({agent.get_knowledge_base(knowledgeBaseId=kb_id)['knowledgeBase']['status']})")
        return kb_id
    kb_id = agent.create_knowledge_base(
        name=KB_NAME, description="Melt In Your Mouth Boston Bakery website content", roleArn=role_arn,
        knowledgeBaseConfiguration={"type": "VECTOR", "vectorKnowledgeBaseConfiguration": {
            "embeddingModelArn": f"arn:aws:bedrock:{REGION}::foundation-model/{EMBED_MODEL}",
            "embeddingModelConfiguration": {"bedrockEmbeddingModelConfiguration": {"dimensions": DIMENSION}}}},
        storageConfiguration={"type": "S3_VECTORS", "s3VectorsConfiguration": {"indexArn": index_arn}},
    )["knowledgeBase"]["knowledgeBaseId"]
    while (status := agent.get_knowledge_base(knowledgeBaseId=kb_id)["knowledgeBase"]["status"]) == "CREATING":
        time.sleep(5)
    print(f"  created: {kb_id} ({status})")
    if status != "ACTIVE":
        raise SystemExit(f"knowledge base status {status}")
    save_state(KB_ID=kb_id, KB_REGION=REGION)
    return kb_id


def data_source(kb_id: str, docs_arn: str) -> str:
    step(f"Data source {DS_NAME}")
    if ds_id := load_state().get("DS_ID"):
        print(f"  exists: {ds_id}")
        return ds_id
    ds_id = agent.create_data_source(
        knowledgeBaseId=kb_id, name=DS_NAME,
        dataSourceConfiguration={"type": "S3", "s3Configuration": {
            "bucketArn": docs_arn, "inclusionPrefixes": ["website/"], "bucketOwnerAccountId": ACCOUNT}},
    )["dataSource"]["dataSourceId"]
    print(f"  created: {ds_id}")
    save_state(DS_ID=ds_id)
    return ds_id


def ingest(kb_id: str, ds_id: str) -> None:
    step("Ingestion")
    job = agent.start_ingestion_job(knowledgeBaseId=kb_id, dataSourceId=ds_id)["ingestionJob"]
    while job["status"] in ("STARTING", "IN_PROGRESS"):
        time.sleep(5)
        job = agent.get_ingestion_job(knowledgeBaseId=kb_id, dataSourceId=ds_id,
                                      ingestionJobId=job["ingestionJobId"])["ingestionJob"]
    print(f"  {job['status']}: {json.dumps(job.get('statistics', {}))}")
    for reason in job.get("failureReasons", []):
        print(f"  failure: {reason}")
    if job["status"] != "COMPLETE":
        raise SystemExit("ingestion did not complete")


def main():
    docs_arn = docs_bucket()
    index_arn = vector_index()
    role_arn = kb_role(docs_arn, index_arn)
    kb_id = knowledge_base(role_arn, index_arn)
    ds_id = data_source(kb_id, docs_arn)
    ingest(kb_id, ds_id)
    print(f"\nDone. KB_ID={kb_id}  (saved to knowledge-base/kb.env; `source` it before running the concierge)")


if __name__ == "__main__":
    main()
