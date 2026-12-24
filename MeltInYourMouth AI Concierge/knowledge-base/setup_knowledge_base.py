"""
Setup script for Melt In Your Mouth Bedrock Knowledge Base.

This script:
1. Creates an S3 bucket and uploads the JSONL data files
2. Creates an IAM role for Bedrock to access S3 and OpenSearch
3. Creates the Knowledge Base in Bedrock
4. Creates a data source pointing to S3
5. Starts the ingestion job to index the documents

Run once before using the chatbot with KB integration.
Usage:
    source "AWS credentials.sh"
    python3 setup_knowledge_base.py
"""

import boto3
import json
import time
import os

# ---------------------------------------------------------
# CONFIGURATION — update these as needed
# ---------------------------------------------------------
REGION          = "us-east-1"
BUCKET_NAME     = "meltinyourmouth-kb-docs"          # must be globally unique
KB_NAME         = "meltinyourmouth-kb"
KB_DESCRIPTION  = "Melt In Your Mouth Boston Bakery knowledge base"
EMBEDDING_MODEL = "amazon.titan-embed-text-v2:0"

JSONL_FILES = [
    "meltinyourmouth_menu.jsonl",
    "meltinyourmouth_faq.jsonl",
    "meltinyourmouth_homepage.jsonl",
    "meltinyourmouth_story.jsonl",
    "meltinyourmouth_ordering.jsonl",
    "meltinyourmouth_events_catering.jsonl",
]

# ---------------------------------------------------------
# AWS CLIENTS
# ---------------------------------------------------------
session     = boto3.Session(region_name=REGION)
s3          = session.client("s3")
iam         = session.client("iam")
bedrock_agent = session.client("bedrock-agent", region_name=REGION)
sts         = session.client("sts")

ACCOUNT_ID = sts.get_caller_identity()["Account"]

# ---------------------------------------------------------
# STEP 1 — Create S3 bucket and upload files
# ---------------------------------------------------------
def setup_s3():
    print(f"\n[1/4] Setting up S3 bucket: {BUCKET_NAME}")
    try:
        if REGION == "us-east-1":
            s3.create_bucket(Bucket=BUCKET_NAME)
        else:
            s3.create_bucket(
                Bucket=BUCKET_NAME,
                CreateBucketConfiguration={"LocationConstraint": REGION}
            )
        print(f"  Created bucket: {BUCKET_NAME}")
    except s3.exceptions.BucketAlreadyOwnedByYou:
        print(f"  Bucket already exists: {BUCKET_NAME}")
    except Exception as e:
        print(f"  Bucket may already exist or error: {e}")

    # Convert JSONL to plain text for better KB ingestion
    for filename in JSONL_FILES:
        if not os.path.exists(filename):
            print(f"  WARNING: {filename} not found, skipping")
            continue

        # Convert JSONL to readable text format
        txt_filename = filename.replace(".jsonl", ".txt")
        with open(filename, "r") as f:
            lines = [line.strip() for line in f if line.strip()]

        with open(txt_filename, "w") as f:
            for line in lines:
                try:
                    obj = json.loads(line)
                    # Write as readable key: value pairs
                    f.write(" | ".join(f"{k}: {v}" for k, v in obj.items()) + "\n")
                except json.JSONDecodeError:
                    f.write(line + "\n")

        s3.upload_file(txt_filename, BUCKET_NAME, txt_filename)
        print(f"  Uploaded: {txt_filename}")
        os.remove(txt_filename)

    print(f"  S3 setup complete.")
    return f"arn:aws:s3:::{BUCKET_NAME}"

# ---------------------------------------------------------
# STEP 2 — Create IAM role for Bedrock Knowledge Base
# ---------------------------------------------------------
def setup_iam_role():
    role_name = "BedrockKBRole-MeltInYourMouth"
    print(f"\n[2/4] Setting up IAM role: {role_name}")

    trust_policy = {
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Service": "bedrock.amazonaws.com"},
            "Action": "sts:AssumeRole",
            "Condition": {
                "StringEquals": {"aws:SourceAccount": ACCOUNT_ID},
                "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock:{REGION}:{ACCOUNT_ID}:knowledge-base/*"}
            }
        }]
    }

    inline_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:ListBucket"],
                "Resource": [
                    f"arn:aws:s3:::{BUCKET_NAME}",
                    f"arn:aws:s3:::{BUCKET_NAME}/*"
                ]
            },
            {
                "Effect": "Allow",
                "Action": [
                    "bedrock:InvokeModel",
                    "bedrock:ListFoundationModels"
                ],
                "Resource": "*"
            },
            {
                "Effect": "Allow",
                "Action": [
                    "aoss:APIAccessAll"
                ],
                "Resource": "*"
            }
        ]
    }

    try:
        role = iam.create_role(
            RoleName=role_name,
            AssumeRolePolicyDocument=json.dumps(trust_policy),
            Description="Role for Bedrock Knowledge Base to access S3 and OpenSearch"
        )
        role_arn = role["Role"]["Arn"]
        print(f"  Created role: {role_arn}")
    except iam.exceptions.EntityAlreadyExistsException:
        role_arn = iam.get_role(RoleName=role_name)["Role"]["Arn"]
        print(f"  Role already exists: {role_arn}")

    iam.put_role_policy(
        RoleName=role_name,
        PolicyName="BedrockKBInlinePolicy",
        PolicyDocument=json.dumps(inline_policy)
    )
    print(f"  Attached inline policy.")
    print(f"  Waiting 10s for IAM role to propagate...")
    time.sleep(10)
    return role_arn

# ---------------------------------------------------------
# STEP 3 — Create Knowledge Base
# ---------------------------------------------------------
def create_knowledge_base(role_arn):
    print(f"\n[3/4] Creating Knowledge Base: {KB_NAME}")

    try:
        response = bedrock_agent.create_knowledge_base(
            name=KB_NAME,
            description=KB_DESCRIPTION,
            roleArn=role_arn,
            knowledgeBaseConfiguration={
                "type": "VECTOR",
                "vectorKnowledgeBaseConfiguration": {
                    "embeddingModelArn": f"arn:aws:bedrock:{REGION}::foundation-model/{EMBEDDING_MODEL}"
                }
            },
            storageConfiguration={
                "type": "OPENSEARCH_SERVERLESS",
                "opensearchServerlessConfiguration": {
                    "collectionArn": "",   # Bedrock will auto-create this
                    "vectorIndexName": "bedrock-knowledge-base-default-index",
                    "fieldMapping": {
                        "vectorField": "bedrock-knowledge-base-default-vector",
                        "textField": "AMAZON_BEDROCK_TEXT_CHUNK",
                        "metadataField": "AMAZON_BEDROCK_METADATA"
                    }
                }
            }
        )
        kb_id = response["knowledgeBase"]["knowledgeBaseId"]
        print(f"  Knowledge Base created: {kb_id}")
        return kb_id
    except Exception as e:
        print(f"  Error creating KB: {e}")
        raise

# ---------------------------------------------------------
# STEP 4 — Create data source and ingest
# ---------------------------------------------------------
def create_data_source_and_ingest(kb_id):
    print(f"\n[4/4] Creating data source and starting ingestion")

    ds_response = bedrock_agent.create_data_source(
        knowledgeBaseId=kb_id,
        name="meltinyourmouth-s3-source",
        dataSourceConfiguration={
            "type": "S3",
            "s3Configuration": {
                "bucketArn": f"arn:aws:s3:::{BUCKET_NAME}"
            }
        },
        vectorIngestionConfiguration={
            "chunkingConfiguration": {
                "chunkingStrategy": "FIXED_SIZE",
                "fixedSizeChunkingConfiguration": {
                    "maxTokens": 300,
                    "overlapPercentage": 20
                }
            }
        }
    )
    ds_id = ds_response["dataSource"]["dataSourceId"]
    print(f"  Data source created: {ds_id}")

    # Start ingestion
    ingest_response = bedrock_agent.start_ingestion_job(
        knowledgeBaseId=kb_id,
        dataSourceId=ds_id
    )
    job_id = ingest_response["ingestionJob"]["ingestionJobId"]
    print(f"  Ingestion job started: {job_id}")
    print(f"  Waiting for ingestion to complete...")

    # Poll until done
    while True:
        status_response = bedrock_agent.get_ingestion_job(
            knowledgeBaseId=kb_id,
            dataSourceId=ds_id,
            ingestionJobId=job_id
        )
        status = status_response["ingestionJob"]["status"]
        print(f"  Status: {status}")
        if status in ("COMPLETE", "FAILED", "STOPPED"):
            break
        time.sleep(10)

    if status == "COMPLETE":
        print(f"\n  Ingestion complete!")
    else:
        print(f"\n  Ingestion ended with status: {status}")

    return ds_id

# ---------------------------------------------------------
# MAIN
# ---------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("Melt In Your Mouth — Bedrock Knowledge Base Setup")
    print("=" * 60)

    setup_s3()
    role_arn = setup_iam_role()
    kb_id = create_knowledge_base(role_arn)
    ds_id = create_data_source_and_ingest(kb_id)

    print("\n" + "=" * 60)
    print("SETUP COMPLETE")
    print(f"  Knowledge Base ID : {kb_id}")
    print(f"  Data Source ID    : {ds_id}")
    print(f"  S3 Bucket         : {BUCKET_NAME}")
    print("\nAdd this to your chatbot:")
    print(f'  KNOWLEDGE_BASE_ID = "{kb_id}"')
    print("=" * 60)
