"""SheerID Student Verifier - YouTube Student Premium."""
import logging
import time
from typing import Dict, Optional

from utils.captcha_solver import CaptchaSolver
from utils.sheerid_base import BaseSheerIDVerifier

from . import config
from .name_generator import NameGenerator, generate_email, generate_birth_date
from .img_generator import generate_psu_email, generate_image

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# Global CAPTCHA solver instance (auto-solving fallback)
_captcha_solver = CaptchaSolver(
    service=config.CAPTCHA_SERVICE,
    api_key=config.CAPTCHA_API_KEY,
    timeout=config.CAPTCHA_SOLVE_TIMEOUT,
    sitekey=config.SHEERID_CAPTCHA_SITEKEY,
    page_url=config.SHEERID_CAPTCHA_PAGE_URL,
)


class SheerIDVerifier(BaseSheerIDVerifier):
    """SheerID student identity verifier for YouTube Student Premium."""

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
        poll_for_result: bool = False,
        max_poll_wait: int = 60,
        poll_interval: int = 10,
        captcha_token: Optional[str] = None,
    ) -> Dict:
        """Execute the full YouTube Student Premium verification flow.

        Args:
            captcha_token: hCaptcha / Turnstile token required by SheerID 2026 API.
            poll_for_result: Whether to poll SheerID for final result.
            max_poll_wait: Maximum seconds to wait for result.
            poll_interval: Seconds between poll attempts.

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

            school_id = school_id or config.DEFAULT_SCHOOL_ID
            school = config.SCHOOLS[school_id]

            if not email:
                email = generate_psu_email(first_name, last_name)
            if not birth_date:
                birth_date = generate_birth_date()

            logger.info("Student info: %s %s", first_name, last_name)
            logger.info("Email: %s", email)
            logger.info("School: %s", school["name"])
            logger.info("Birth date: %s", birth_date)
            logger.info("Verification ID: %s", self.verification_id)

            # Step 1: Generate student ID PNG
            logger.info("Step 1/4: Generating student ID PNG...")
            img_data = generate_image(first_name, last_name, school_id)
            file_size = len(img_data)
            logger.info("PNG size: %.2f KB", file_size / 1024)

            # Step 2: Submit student personal info
            logger.info("Step 2/4: Submitting student information...")
            step2_body = {
                "firstName": first_name,
                "lastName": last_name,
                "birthDate": birth_date,
                "email": email,
                "phoneNumber": "",
                "organization": {
                    "id": int(school_id),
                    "idExtended": school["idExtended"],
                    "name": school["name"],
                },
                "deviceFingerprintHash": self.device_fingerprint,
                "locale": "en-US",
                "metadata": self._inject_captcha(
                    {
                        "marketConsentValue": False,
                        "refererUrl": (
                            f"{config.SHEERID_BASE_URL}/verify/{config.PROGRAM_ID}/"
                            f"?verificationId={self.verification_id}"
                        ),
                        "verificationId": self.verification_id,
                        "flags": (
                            '{"collect-info-step-email-first":"default",'
                            '"doc-upload-considerations":"default",'
                            '"doc-upload-may24":"default",'
                            '"doc-upload-redesign-use-legacy-message-keys":false,'
                            '"docUpload-assertion-checklist":"default",'
                            '"font-size":"default",'
                            '"include-cvec-field-france-student":"not-labeled-optional"}'
                        ),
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
                    f"{config.SHEERID_BASE_URL}/rest/v2/verification/"
                    f"{self.verification_id}/step/collectStudentPersonalInfo"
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
            if current_step in ["sso", "collectStudentPersonalInfo"]:
                logger.info("Step 3/4: Skipping SSO verification...")
                step3_data, _ = self._request(
                    "DELETE",
                    (
                        f"{config.SHEERID_BASE_URL}/rest/v2/verification/"
                        f"{self.verification_id}/step/sso"
                    ),
                )
                logger.info("Step 3 completed: %s", step3_data.get("currentStep"))
                current_step = step3_data.get("currentStep", current_step)

            # Step 4: Upload document and complete
            logger.info("Step 4/4: Requesting upload URL and submitting document...")
            step4_body = {
                "files": [
                    {
                        "fileName": "student_card.png",
                        "mimeType": "image/png",
                        "fileSize": file_size,
                    }
                ]
            }
            step4_data, step4_status = self._request(
                "POST",
                (
                    f"{config.SHEERID_BASE_URL}/rest/v2/verification/"
                    f"{self.verification_id}/step/docUpload"
                ),
                step4_body,
            )
            if not step4_data.get("documents"):
                raise Exception("Failed to obtain upload URL")

            upload_url = step4_data["documents"][0]["uploadUrl"]
            logger.info("Upload URL obtained successfully")
            if not self._upload_to_s3(upload_url, img_data, "image/png"):
                raise Exception("S3 upload failed")
            logger.info("Student ID uploaded successfully")

            step6_data, _ = self._request(
                "POST",
                (
                    f"{config.SHEERID_BASE_URL}/rest/v2/verification/"
                    f"{self.verification_id}/step/completeDocUpload"
                ),
            )
            logger.info(
                "Document submission completed: %s", step6_data.get("currentStep")
            )
            final_status = step6_data

            result = {
                "success": True,
                "pending": True,
                "message": "Document submitted, awaiting review",
                "verification_id": self.verification_id,
                "redirect_url": final_status.get("redirectUrl")
                if isinstance(final_status, dict)
                else None,
                "status": final_status,
            }

            # Optional: poll SheerID for final result
            if poll_for_result:
                logger.info("Polling for verification result (max %ds)...", max_poll_wait)
                polled = self._poll_for_result(max_poll_wait, poll_interval)
                if polled:
                    result["success"] = polled.get("success", False)
                    result["pending"] = polled.get("pending", True)
                    result["message"] = polled.get("message", result["message"])
                    result["reward_code"] = polled.get("reward_code")
                    result["status"] = polled.get("status", final_status)

            return result

        except Exception as e:
            logger.error("Verification failed: %s", e)
            return {
                "success": False,
                "message": str(e),
                "verification_id": self.verification_id,
            }

    def _poll_for_result(
        self, max_wait: int, interval: int
    ) -> Optional[Dict]:
        """Poll my.sheerid.com for the final verification result."""
        start_time = time.time()
        while True:
            elapsed = int(time.time() - start_time)
            if elapsed >= max_wait:
                logger.info("Polling timed out after %ds", elapsed)
                return None

            try:
                status_data, status_code = self.fetch_verification_status(
                    self.verification_id
                )
                if status_code == 200 and isinstance(status_data, dict):
                    current_step = status_data.get("currentStep")
                    reward_code = self.extract_reward_code(status_data)

                    if current_step == "success":
                        return {
                            "success": True,
                            "pending": False,
                            "message": "Verification approved",
                            "reward_code": reward_code,
                            "status": status_data,
                        }
                    elif current_step == "error":
                        error_ids = status_data.get("errorIds", [])
                        return {
                            "success": False,
                            "pending": False,
                            "message": f"Verification failed: {', '.join(error_ids) if error_ids else 'Unknown error'}",
                            "status": status_data,
                        }
            except Exception as e:
                logger.warning("Polling error: %s", e)

            time.sleep(interval)


def main():
    """Command-line interface."""
    import sys

    print("=" * 60)
    print("SheerID Student Identity Verification Tool - YouTube Student Premium")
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
    if result.get("reward_code"):
        print(f"Reward Code: {result['reward_code']}")
    print("=" * 60)

    return 0 if result["success"] else 1


if __name__ == "__main__":
    exit(main())
