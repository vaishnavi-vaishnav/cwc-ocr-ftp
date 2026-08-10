"""
Email notification service
"""

import smtplib
import logging
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

logger = logging.getLogger(__name__)


class EmailService:
    """Email notification service"""

    def __init__(self, smtp_server: str, smtp_port: int, username: str, password: str, sender_email: str):
        self.smtp_server = smtp_server
        self.smtp_port = smtp_port
        self.sender_email = sender_email
        self.username = username
        self.password = password

    def send_email(
        self,
        to_email: str,
        subject: str,
        html_content: str
    ) -> bool:
        """Send HTML email notification"""
        try:
            logger.info(f"📧 Preparing email to: {to_email}")

            message = MIMEMultipart('alternative')
            message['Subject'] = subject
            message['From'] = self.sender_email
            message['To'] = to_email

            part = MIMEText(html_content, 'html')
            message.attach(part)

            with smtplib.SMTP(self.smtp_server, self.smtp_port) as server:
                server.starttls()
                server.login(self.username, self.password)
                server.send_message(message)

            logger.info(f"✅ Email sent to: {to_email}")
            return True

        except Exception as e:
            logger.error(f"❌ Email send failed: {str(e)}")
            return False

    @staticmethod
    def prepare_invoice_notification_html(
        bts_no: str,
        vendor_name: str,
        invoice_number: str,
        invoice_date: str,
        invoice_amount: str,
        sender_email: str = "notifications@erpcwc.com"
    ) -> str:
        """Prepare HTML content for invoice notification email"""
        return f"""
        <html>
        <head>
            <meta charset="UTF-8">
            <title>Invoice Submitted</title>
            <style>
                body {{ font-family: Arial, sans-serif; color: #333; }}
                .container {{ max-width: 600px; margin: auto; }}
                .header {{ background-color: #3498db; color: white; padding: 20px; border-radius: 5px 5px 0 0; }}
                .content {{ background-color: #f9f9f9; padding: 20px; border: 1px solid #ddd; }}
                table {{ width: 100%; border-collapse: collapse; margin: 20px 0; }}
                th, td {{ padding: 10px; text-align: left; border: 1px solid #ddd; }}
                th {{ background-color: #3498db; color: white; }}
                .footer {{ background-color: #f0f0f0; padding: 10px; border-radius: 0 0 5px 5px; font-size: 12px; }}
                .note {{ color: #e74c3c; font-weight: bold; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h2>Invoice Submitted</h2>
                </div>
                <div class="content">
                    <p>Dear Sir/Madam,</p>
                    <p>This is to notify that the below Vendor Invoice has been <strong>Pending for your action</strong>.</p>

                    <h3>Vendor Invoice Details</h3>
                    <table>
                        <tr>
                            <th>BTS No.</th>
                            <td>{bts_no}</td>
                        </tr>
                        <tr>
                            <th>Vendor Name</th>
                            <td>{vendor_name}</td>
                        </tr>
                        <tr>
                            <th>Invoice Number</th>
                            <td>{invoice_number}</td>
                        </tr>
                        <tr>
                            <th>Invoice Date</th>
                            <td>{invoice_date}</td>
                        </tr>
                        <tr>
                            <th>Invoice Amount</th>
                            <td>{invoice_amount}</td>
                        </tr>
                    </table>

                    <p><span class="note">Note:</span> Please <strong>DO NOT REPLY!</strong> This is an Auto Generated mail alert from OCR Invoice System.</p>
                </div>
                <div class="footer">
                    <p>© CWC Invoice Processing System | {sender_email}</p>
                </div>
            </div>
        </body>
        </html>
        """
