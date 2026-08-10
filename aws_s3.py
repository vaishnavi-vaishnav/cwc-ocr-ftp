"""
AWS S3 service for document upload
"""

import boto3
import logging
from botocore.exceptions import ClientError, NoCredentialsError

logger = logging.getLogger(__name__)


class S3Service:
    """AWS S3 service integration"""

    def __init__(self, access_key: str, secret_key: str, bucket_name: str, region: str):
        try:
            self.s3_client = boto3.client(
                's3',
                region_name=region,
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key
            )
            self.bucket_name = bucket_name
            logger.info("✅ S3 client initialized")
        except Exception as e:
            logger.error(f"❌ S3 initialization failed: {str(e)}")
            self.s3_client = None

    def upload_file(
        self,
        file_content: bytes,
        s3_key: str,
        content_type: str = 'application/pdf'
    ) -> str:
        """
        Upload file to S3

        Args:
            file_content: File content as bytes
            s3_key: S3 object key (path), e.g., "BTS/1000000006/invoice.pdf"
            content_type: MIME type

        Returns:
            S3 URL if successful, None otherwise
        """
        try:
            if not self.s3_client:
                logger.error("❌ S3 client not initialized")
                return None

            logger.info(f"📤 Uploading to S3: {s3_key}")

            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=s3_key,
                Body=file_content,
                ContentType=content_type
            )

            s3_url = f"s3://{self.bucket_name}/{s3_key}"
            logger.info(f"✅ File uploaded to S3: {s3_url}")
            return s3_url

        except NoCredentialsError:
            logger.error("❌ AWS credentials not found")
            return None

        except ClientError as e:
            logger.error(f"❌ S3 upload failed: {str(e)}")
            return None

        except Exception as e:
            logger.error(f"❌ Unexpected error in S3 upload: {str(e)}")
            return None

    def file_exists(self, s3_key: str) -> bool:
        """Check if file exists in S3"""
        try:
            if not self.s3_client:
                return False

            self.s3_client.head_object(Bucket=self.bucket_name, Key=s3_key)
            return True

        except ClientError as e:
            if e.response['Error']['Code'] == '404':
                return False
            logger.error(f"Error checking file existence: {str(e)}")
            return False
