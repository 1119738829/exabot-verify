"""SheerID Teacher Verifier - ChatGPT Teacher K12."""
import logging
from typing import Dict, Optional

from utils.captcha_solver import CaptchaSolver
from utils.sheerid_base import BaseSheerIDVerifier

from k12 import config
from k12.name_generator import NameGenerator, generate_email, generate_birth_date
from k12.img_generator import generate_teacher_pdf, generate_teacher_png

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# Configuration constants
PROGRAM_ID = config.PROGRAM_ID
SHEERID_BASE_URL = config.SHEERID_BASE_URL
MY_SHEERID_URL = config.MY_SHEERID_URL
SCHOOLS = config.SCHOOLS
DEFAULT_SCHOOL_ID = config.DEFAULT_SCHOOL_ID

# Global CAPTCHA solver instance (auto-solving fallback)
_captcha_solver = CaptchaSolver(
    service=config.CAPTCHA_SERVICE,
    api_key=config.CAPTCHA_API_KEY,
    timeout=config.CAPTCHA_SOLVE_TIMEOUT,
    sitekey=config.SHEERID_CAPTCHA_SITEKEY,
    page_url=config.SHEERID_CAPTCHA_PAGE_URL,
)


class SheerIDVerifier(BaseSheerIDVerifier):
    """SheerID teacher identity verifier for ChatGPT Teacher K12."""

    def __init__(self, verification_id: str):
        super().__init__(
            verification_id=verification_id,
            program_id=config.PROGRAM_ID,
            base_url=config.SHEERID_BASE_URL,
            my_sheerid_url=config.MY_SHEERID_URL,
            captcha_solver=_captcha_solver,
        )

    def verify(
        self,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        email: Optional[str] = None,
        birth_date: Optional[str] = None,
        school_id: Optional[str] = None,
        hcaptcha_token: Optional[str] = None,
        turnstile_token: Optional[str] = None,
        captcha_token: Optional[str] = None,
    ) -> Dict:
        """Execute the full teacher verification flow.

        Args:
            captcha_token: hCaptcha / Turnstile token required by SheerID 2026 API.

        Returns:
            Dict with verification result
        """
        try:
            if captcha_token:
                self.set_captcha_token(captcha_token)

            current_step = "initial"

            if not first_name or not last_name:
                name = NameGenerator.generate()
                first_name = name["first_name"]
                last_name = name["last_name"]

            school_id = school_id or DEFAULT_SCHOOL_ID
            school = SCHOOLS[school_id]

            if not email:
                email = generate_email()

            if not birth_date:
                birth_date = generate_birth_date()

            logger.info("Teacher info: %s %s", first_name, last_name)
            logger.info("Email: %s", email)
            logger.info("School: %s", school["name"])
            logger.info("Birth date: %s", birth_date)
            logger.info("Verification ID: %s", self.verification_id)

            # Step 1: Generate teacher PDF and PNG
            logger.info("Step 1/4: Generating teacher ID PDF and PNG...")
            pdf_data = generate_teacher_pdf(first_name, last_name)
            png_data = generate_teacher_png(first_name, last_name)
            pdf_size = len(pdf_data)
            png_size = len(png_data)
            logger.info(
                "PDF size: %.2f KB, PNG size: %.2f KB",
                pdf_size / 1024,
                png_size / 1024,
            )

            # Step 2: Submit teacher personal info
            logger.info("Step 2/4: Submitting teacher information...")
            step2_body = {
                "firstName": first_name,
                "lastName": last_name,
                "birthDate": birth_date,
                "email": email,
                "phoneNumber": "",
                "organization": {
                    "id": school["id"],
                    "idExtended": school["idExtended"],
                    "name": school["name"],
                },
                "deviceFingerprintHash": self.device_fingerprint,
                "locale": "en-US",
                "metadata": self._inject_captcha(
                    {
                        "marketConsentValue": False,
                        "refererUrl": (
                            f"{SHEERID_BASE_URL}/verify/{PROGRAM_ID}/"
                            f"?verificationId={self.verification_id}"
                        ),
                        "verificationId": self.verification_id,
                        "submissionOptIn": (
                            "By submitting the personal information above, I acknowledge that "
                            "my personal information is being collected under the privacy policy "
                            "of the business from which I am seeking a discount"
                        ),
                    }
                ),
            }

            step2_data, step2_status = self._request(
                "POST",
                (
                    f"{SHEERID_BASE_URL}/rest/v2/verification/"
                    f"{self.verification_id}/step/collectTeacherPersonalInfo"
                ),
                step2_body,
            )

            if step2_status != 200:
                raise Exception(
                    f"Step 2 failed (status {step2_status}): {step2_data}"
                )
            self._check_step_error(step2_data, "Step 2")

            logger.info("Step 2 completed: %s", step2_data.get("currentStep"))
            current_step = step2_data.get("currentStep", current_step)

            # Step 3: Skip SSO if needed
            if current_step in ["sso", "collectTeacherPersonalInfo"]:
                logger.info("Step 3/4: Skipping SSO verification...")
                step3_data, _ = self._request(
                    "DELETE",
                    (
                        f"{SHEERID_BASE_URL}/rest/v2/verification/"
                        f"{self.verification_id}/step/sso"
                    ),
                )
                logger.info("Step 3 completed: %s", step3_data.get("currentStep"))
                current_step = step3_data.get("currentStep", current_step)

            # Step 4: Upload documents and complete
            logger.info("Step 4/4: Requesting upload URLs and submitting documents...")
            step4_body = {
                "files": [
                    {
                        "fileName": "teacher_document.pdf",
                        "mimeType": "application/pdf",
                        "fileSize": pdf_size,
                    },
                    {
                        "fileName": "teacher_document.png",
                        "mimeType": "image/png",
                        "fileSize": png_size,
                    },
                ]
            }

            step4_data, step4_status = self._request(
                "POST",
                (
                    f"{SHEERID_BASE_URL}/rest/v2/verification/"
                    f"{self.verification_id}/step/docUpload"
                ),
                step4_body,
            )

            documents = step4_data.get("documents") or []
            if len(documents) < 2:
                raise Exception("Failed to obtain upload URLs")

            pdf_upload_url = documents[0]["uploadUrl"]
            png_upload_url = documents[1]["uploadUrl"]
            logger.info("Upload URLs obtained successfully")

            if not self._upload_to_s3(pdf_upload_url, pdf_data, "application/pdf"):
                raise Exception("PDF upload failed")
            if not self._upload_to_s3(png_upload_url, png_data, "image/png"):
                raise Exception("PNG upload failed")
            logger.info("Teacher ID PDF/PNG uploaded successfully")

            step6_data, _ = self._request(
                "POST",
                (
                    f"{SHEERID_BASE_URL}/rest/v2/verification/"
                    f"{self.verification_id}/step/completeDocUpload"
                ),
            )
            logger.info(
                "Document submission completed: %s", step6_data.get("currentStep")
            )
            final_status = step6_data

            return {
                "success": True,
                "pending": True,
                "message": "Document submitted, awaiting review",
                "verification_id": self.verification_id,
                "redirect_url": final_status.get("redirectUrl")
                if isinstance(final_status, dict)
                else None,
                "status": final_status,
            }

        except Exception as e:
            logger.error("Verification failed: %s", e)
            return {
                "success": False,
                "message": str(e),
                "verification_id": self.verification_id,
            }


def main():
    """Command-line interface."""
    import sys

    print("=" * 60)
    print("SheerID Teacher Identity Verification Tool - ChatGPT Teacher K12")
    print("=" * 60)
    print()

    if len(sys.argv) > 1:
        url = sys.argv[1]
    else:
        url = input("Enter SheerID verification URL: ").strip()

    if not url:
        print("Error: No URL provided")
        sys.exit(1)

    verification_id = SheerIDVerifier.parse_verification_id(url)
    if not verification_id:
        print("Error: Invalid verification ID format")
        sys.exit(1)

    print(f"Parsed verification ID: {verification_id}")
    print()

    with SheerIDVerifier(verification_id) as verifier:
        result = verifier.verify()

    print()
    print("=" * 60)
    print("Verification Result:")
    print("=" * 60)
    print(f"Status: {'Success' if result['success'] else 'Failed'}")
    print(f"Message: {result['message']}")
    if result.get("redirect_url"):
        print(f"Redirect URL: {result['redirect_url']}")
    print("=" * 60)

    return 0 if result["success"] else 1


if __name__ == "__main__":
    exit(main())
