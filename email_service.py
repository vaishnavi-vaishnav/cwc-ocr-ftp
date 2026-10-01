import os
import smtplib
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
from dotenv import load_dotenv
import ssl

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('email.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger('email_service')

class EmailService:
    """Email service with SMTP and SendGrid support"""

    def __init__(self, smtp_server=None, smtp_port=None, username=None, password=None, sender_email=None):
        # Accept parameters from processor, fallback to environment variables
        self.smtp_server = smtp_server or os.getenv("SMTP_SERVER")
        self.smtp_port = smtp_port or int(os.getenv("SMTP_PORT", 587))
        self.smtp_username = username or os.getenv("SMTP_USERNAME")
        self.smtp_password = password or os.getenv("SMTP_PASSWORD")
        self.sender_email = sender_email or os.getenv("SENDER_EMAIL")
        self.app_url = os.getenv("APP_URL", "http://localhost:5002")
        self.use_sendgrid = os.getenv("USE_SENDGRID", "false").lower() == "true"

        # Ensure required SMTP credentials are set
        if not all([self.smtp_server, self.smtp_port, self.smtp_username, self.smtp_password, self.sender_email]):
            logger.warning("⚠️  Missing SMTP configuration - email notifications may not work")
            logger.warning(f"   SMTP_SERVER: {self.smtp_server}")
            logger.warning(f"   SMTP_PORT: {self.smtp_port}")
            logger.warning(f"   SMTP_USERNAME: {'***' if self.smtp_username else 'NOT SET'}")
            logger.warning(f"   SMTP_PASSWORD: {'***' if self.smtp_password else 'NOT SET'}")
            logger.warning(f"   SENDER_EMAIL: {self.sender_email}")

        logger.info(f"✅ Email service initialized - Using {'SendGrid' if self.use_sendgrid else 'SMTP'} | Server: {self.smtp_server}:{self.smtp_port}")

    def _send_email(self, recipient_emails, msg):
        """Internal method to send email via SMTP"""
        try:
            logger.info(f"📧 Attempting to send email to: {recipient_emails}")
            timeout = 30

            if self.use_sendgrid:
                server = smtplib.SMTP(self.smtp_server, self.smtp_port, timeout=timeout)
                server.starttls(context=ssl.create_default_context())
            else:
                if self.smtp_port == 465:
                    context = ssl.create_default_context()
                    server = smtplib.SMTP_SSL(self.smtp_server, self.smtp_port, context=context, timeout=timeout)
                else:
                    server = smtplib.SMTP(self.smtp_server, self.smtp_port, timeout=timeout)
                    if self.smtp_port == 587:
                        server.starttls(context=ssl.create_default_context())

            server.set_debuglevel(0)
            server.login(self.smtp_username, self.smtp_password)
            server.send_message(msg)
            server.quit()
            logger.info(f"✅ Email successfully sent to {recipient_emails}")
            return True

        except smtplib.SMTPAuthenticationError as e:
            logger.error(f"❌ SMTP Authentication failed: {str(e)}")
            return False
        except smtplib.SMTPException as e:
            logger.error(f"❌ SMTP error occurred: {str(e)}")
            return False
        except Exception as e:
            logger.error(f"❌ Unexpected error while sending email: {str(e)}")
            return False

    def send_email(self, to_email: str, subject: str, html_content: str) -> bool:
        """Send HTML email to recipient"""
        try:
            msg = MIMEMultipart('alternative')
            msg['From'] = self.sender_email
            msg['To'] = to_email
            msg['Subject'] = subject

            # Attach HTML content
            msg.attach(MIMEText(html_content, 'html'))

            logger.info(f"📝 HTML email content prepared for {to_email}")
            return self._send_email(to_email, msg)

        except Exception as e:
            logger.error(f"❌ Error preparing HTML email: {str(e)}")
            return False

    def send_html_email(self, to_email: str, subject: str, html_content: str) -> bool:
        """Alias for send_email for compatibility"""
        return self.send_email(to_email, subject, html_content)
