import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

def send_text_email(to_email, subject, body):
    # sender_email = "web.admin@jpcsteel.in"
    # sender_password = "Web.admin@2025"
    sender_email = "Jpcsteelindia@gmail.com"
    sender_password = "vovleksomgmbyzrf"

    try:
        # Set up the message
        msg = MIMEMultipart()
        msg['From'] = sender_email
        msg['To'] = to_email
        msg['Subject'] = subject
        msg.attach(MIMEText(body, 'plain'))

        # Connect to Gmail SMTP
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()  # Secure the connection
        server.login(sender_email, sender_password)

        # Send email
        server.send_message(msg)
        server.quit()
        print(f"✅ Email sent successfully to {to_email}")
        return True

    except Exception as e:
        print(f"❌ Failed to send email to {to_email}: {e}")
        return False