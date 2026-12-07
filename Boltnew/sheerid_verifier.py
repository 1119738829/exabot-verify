"""SheerID Teacher Verifier - Bolt.new Teacher."""
import logging
import random
from typing import Dict, Optional, Tuple

import httpx

from utils.captcha_solver import CaptchaSolver
from utils.sheerid_base import BaseSheerIDVerifier

from . import config
from .name_generator import NameGenerator, generate_birth_date
from .img_generator import generate_images, generate_psu_email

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
    """SheerID teacher identity verifier for Bolt.new Teacher."""

    def __init__(
        self,
        install_page_url: str,
        verification_id: Optional[str] = None,
        captcha_solver: Optional[CaptchaSolver] = None,
    ):
        super().__init__(
            verification_id=verification_id,
            program_id=config.PROGRAM_ID,
            base_url=config.SHEERID_BASE_URL,
            my_sheerid_url=config.MY_SHEERID_URL,
            captcha_solver=captcha_solver or _captcha_solver,
        )
        self.install_page_url = self.normalize_url(install_page_url)
        self.external_user_id = self.parse_external_user_id(self.install_page_url)

    @staticmethod
    def normalize_url(url: str) -> str:
        """Normalize URL (kept as-is for compatibility)."""
        return url

    @staticmethod
    def parse_verification_id(url: str) -> Optional[str]:
        """Extract verificationId from a SheerID URL."""
        import re

        match = re.search(r"verificationId=([a-f0-9]+)", url, re.IGNORECASE)
        if match:
            return match.group(1)
        return None

    @staticmethod
    def parse_external_user_id(url: str) -> Optional[str]:
        """Extract externalUserId from a SheerID URL."""
        import re

        match = re.search(r"externalUserId=([^&]+)", url, re.IGNORECASE)
        if match:
            return match.group(1)
        return None

    def create_verification(self) -> str:
        """Request a new verificationId from my.sheerid.com using installPageUrl."""
        body = {
            "programId": config.PROGRAM_ID,
            "installPageUrl": self.install_page_url,
        }
        data, status = self._request(
            "POST", f"{config.MY_SHEERID_URL}/rest/v2/verification/", body
        )
        if status != 200 or not isinstance(data, dict) or not data.get("verificationId"):
            raise Exception(
                f"Verification creation failed (status {status}): {data}"
            )

        self.verification_id = data["verificationId"]
        logger.info("Obtained verificationId: %s", self.verification_id)
        return self.verification_id

    def verify(
        self,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        email: Optional[str] = None,
        birth_date: Optional[str] = None,
        school_id: Optional[str] = None,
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

            school_id = school_id or config.DEFAULT_SCHOOL_ID
            school = config.SCHOOLS[school_id]

            if not email:
                email = generate_psu_email(first_name, last_name)
            if not birth_date:
                birth_date = generate_birth_date()
            if not self.external_user_id:
                self.external_user_id = str(random.randint(1000000, 9999999))

            if not self.verification_id:
                logger.info("Requesting new verificationId ...")
                self.create_verification()

            logger.info("Teacher info: %s %s", first_name, last_name)
            logger.info("Email: %s", email)
            logger.info("School: %s", school["name"])
            logger.info("Birth date: %s", birth_date)
            logger.info("Verification ID: %s", self.verification_id)

            # Step 1: Generate teacher ID card and employment letter
            logger.info("Step 1/5: Generating teacher ID document PNGs...")
            assets = generate_images(first_name, last_name, school_id)
            for asset in assets:
                logger.info(
                    "  - %s size: %.2f KB",
                    asset["file_name"],
                    len(asset["data"]) / 1024,
                )

            # Step 2: Submit teacher personal info
            logger.info("Step 2/5: Submitting teacher information...")
            step2_body = {
                "firstName": first_name,
                "lastName": last_name,
                "birthDate": "",
                "email": email,
                "phoneNumber": "",
                "organization": {
                    "id": int(school_id),
                    "idExtended": school["idExtended"],
                    "name": school["name"],
                },
                "deviceFingerprintHash": self.device_fingerprint,
                "externalUserId": self.external_user_id,
                "locale": "en-US",
                "metadata": self._inject_captcha(
                    {
                        "marketConsentValue": True,
                        "refererUrl": self.install_page_url,
                        "externalUserId": self.external_user_id,
                        "flags": (
                            '{"doc-upload-considerations":"default",'
                            '"doc-upload-may24":"default",'
                            '"doc-upload-redesign-use-legacy-message-keys":false,'
                            '"docUpload-assertion-checklist":"default",'
                            '"include-cvec-field-france-student":"not-labeled-optional",'
                            '"org-search-overlay":"default",'
                            '"org-selected-display":"default"}'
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
                    f"{self.verification_id}/step/collectTeacherPersonalInfo"
                ),
                step2_body,
            )

            if step2_status != 200:
                raise Exception(
                    f"Step 2 failed (status {step2_status}): {step2_data}"
                )
            if isinstance(step2_data, dict) and step2_data.get("currentStep") == "error":
                error_msg = ", ".join(step2_data.get("errorIds", ["Unknown error"]))
                raise Exception(f"Step 2 error: {error_msg}")

            logger.info("Step 2 completed: %s", step2_data.get("currentStep"))
            current_step = (
                step2_data.get("currentStep", current_step)
                if isinstance(step2_data, dict)
                else current_step
            )

            # Step 3: Skip SSO if needed
            if current_step in ["sso", "collectTeacherPersonalInfo"]:
                logger.info("Step 3/5: Skipping SSO verification...")
                step3_data, _ = self._request(
                    "DELETE",
                    (
                        f"{config.SHEERID_BASE_URL}/rest/v2/verification/"
                        f"{self.verification_id}/step/sso"
                    ),
                )
                logger.info("Step 3 completed: %s", step3_data.get("currentStep"))
                current_step = (
                    step3_data.get("currentStep", current_step)
                    if isinstance(step3_data, dict)
                    else current_step
                )

            # Step 4: Request upload URLs and upload documents
            logger.info("Step 4/5: Requesting upload URLs...")
            step4_body = {
                "files": [
                    {
                        "fileName": asset["file_name"],
                        "mimeType": "image/png",
                        "fileSize": len(asset["data"]),
                    }
                    for asset in assets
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
            if (
                step4_status != 200
                or not isinstance(step4_data, dict)
                or not step4_data.get("documents")
            ):
                raise Exception(f"Failed to obtain upload URLs: {step4_data}")

            documents = step4_data["documents"]
            if len(documents) != len(assets):
                raise Exception(
                    "Number of returned upload tasks does not match file count"
                )

            for doc, asset in zip(documents, assets):
                upload_url = doc.get("uploadUrl")
                if not upload_url:
                    raise Exception("Missing upload URL")
                if not self._upload_to_s3(upload_url, asset["data"], "image/png"):
                    raise Exception(f"S3 upload failed: {asset['file_name']}")
                logger.info("Uploaded %s", asset["file_name"])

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

            # Fetch final status (includes rewardCode)
            final_status, _ = self._request(
                "GET",
                f"{config.MY_SHEERID_URL}/rest/v2/verification/{self.verification_id}",
            )
            reward_code = None
            if isinstance(final_status, dict):
                reward_code = final_status.get("rewardCode") or (
                    final_status.get("rewardData") or {}
                ).get("rewardCode")

            is_success = (
                isinstance(final_status, dict)
                and final_status.get("currentStep") == "success"
            )

            return {
                "success": True,
                "pending": not is_success,
                "message": (
                    "Verification succeeded" if is_success else "Document submitted, awaiting review"
                ),
                "verification_id": self.verification_id,
                "redirect_url": final_status.get("redirectUrl")
                if isinstance(final_status, dict)
                else None,
                "reward_code": reward_code,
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
    print("SheerID Teacher Identity Verification Tool - Bolt.new Teacher")
    print("=" * 60)
    print()

    if len(sys.argv) > 1:
        url = sys.argv[1]
    else:
        url = input(
            "Enter SheerID verification entry URL (with externalUserId): "
        ).strip()

    if not url:
        print("Error: No URL provided")
        sys.exit(1)

    verification_id = SheerIDVerifier.parse_verification_id(url)
    verifier = SheerIDVerifier(url, verification_id=verification_id)

    print(f"Using URL: {verifier.install_page_url}")
    if verifier.verification_id:
        print(f"Parsed verificationId: {verifier.verification_id}")
    if verifier.external_user_id:
        print(f"externalUserId: {verifier.external_user_id}")
    print()

    with verifier:
        result = verifier.verify()

    print()
    print("=" * 60)
    print("Verification Result:")
    print("=" * 60)
    print(f"Status: {'Success' if result['success'] else 'Failed'}")
    print(f"Message: {result['message']}")
    if result.get("reward_code"):
        print(f"Reward Code: {result['reward_code']}")
    if result.get("redirect_url"):
        print(f"Redirect URL: {result['redirect_url']}")
    print("=" * 60)

    return 0 if result["success"] else 1


if __name__ == "__main__":
    exit(main())
