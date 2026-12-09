"""SheerID Military Verifier - ChatGPT Military (Veteran/Active Duty)."""
import logging
from typing import Dict, Optional

from utils.captcha_solver import CaptchaSolver, get_solver
from utils.platforms import get_program_id
from utils.sheerid_base import BaseSheerIDVerifier

from . import config
from .name_generator import NameGenerator, generate_birth_date, generate_discharge_date, generate_email
from .img_generator import generate_image

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# CAPTCHA solvers are created lazily per platform (see utils.captcha_solver)


class SheerIDVerifier(BaseSheerIDVerifier):
    """SheerID military identity verifier."""

    PLATFORM_KEY = "military"

    def __init__(self, verification_id: str):
        super().__init__(
            verification_id=verification_id,
            program_id=get_program_id(self.PLATFORM_KEY),
            base_url=config.SHEERID_BASE_URL,
            my_sheerid_url=config.MY_SHEERID_URL,
            captcha_solver=get_solver(self.PLATFORM_KEY),
        )

    def verify(
        self,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        email: Optional[str] = None,
        birth_date: Optional[str] = None,
        org_id: Optional[str] = None,
        military_status: str = "VETERAN",
        discharge_date: Optional[str] = None,
        captcha_token: Optional[str] = None,
    ) -> Dict:
        """Execute the full military verification flow.

        Steps:
        1. collectMilitaryStatus - set military status
        2. collectInactiveMilitaryPersonalInfo - submit personal info
        3. docUpload - upload military ID
        4. completeDocUpload - finalize submission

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

            org_id = org_id or config.DEFAULT_ORG_ID
            org = config.MILITARY_ORGANIZATIONS[org_id]

            if not email:
                email = self.prepare_email_inbox(
                    first_name, last_name
                ) or generate_email(org["name"].lower().replace(" ", ""))

            if not birth_date:
                birth_date = generate_birth_date()

            if not discharge_date:
                discharge_date = generate_discharge_date()

            if military_status not in config.MILITARY_STATUS_OPTIONS:
                military_status = "VETERAN"

            logger.info("Military info: %s %s", first_name, last_name)
            logger.info("Email: %s", email)
            logger.info("Organization: %s", org["name"])
            logger.info("Status: %s", military_status)
            logger.info("Birth date: %s", birth_date)
            logger.info("Discharge date: %s", discharge_date)
            logger.info("Verification ID: %s", self.verification_id)

            # Step 0: confirm the link is usable before sending any step.
            logger.info("Checking the verification's current step...")
            state, state_status = self._verification_state()
            known_step = state.get("currentStep") if isinstance(state, dict) else None
            session_problem = self._unusable_session_reason(state, state_status)

            if known_step in ("docUpload", "pending", "success"):
                logger.info(
                    "SheerID is already at %s; skipping the information steps",
                    known_step,
                )
                step0_data, step0_status = state, state_status
                current_step = known_step
            elif session_problem:
                logger.info(
                    "Verification %s cannot be continued: %s",
                    self.verification_id,
                    session_problem[1],
                )
                step0_data, step0_status = None, None
            else:
                logger.info("Step 0/4: Collecting military status...")
                step0_body = {"status": military_status}
                step0_data, step0_status = self._request(
                    "POST", self._step_url("collectMilitaryStatus"), step0_body
                )
                if step0_status != 200:
                    raise Exception(
                        f"Step 0 failed (status {step0_status}): {step0_data}"
                    )
                self._check_step_error(step0_data, "Step 0")

            # Get submission URL from step 0 response
            submission_url = None
            if isinstance(step0_data, dict):
                submission_url = step0_data.get("submissionUrl")
                current_step = step0_data.get("currentStep", current_step)
            logger.info("Military status collected. Next step: %s", current_step)

            # Step 1: Generate military ID PNG
            logger.info("Step 1/4: Generating military ID PNG...")
            img_data = generate_image(first_name, last_name, org_id, org["name"])
            file_size = len(img_data)
            logger.info("PNG size: %.2f KB", file_size / 1024)

            # Step 2: Submit military personal info
            logger.info("Step 2/4: Submitting military personal information...")
            target_url = submission_url or (
                f"{config.SHEERID_BASE_URL}/rest/v2/verification/"
                f"{self.verification_id}/step/collectInactiveMilitaryPersonalInfo"
            )
            step2_body = {
                "firstName": first_name,
                "lastName": last_name,
                "birthDate": birth_date,
                "email": email,
                "phoneNumber": "",
                "organization": {
                    "id": org["id"],
                    "idExtended": org["idExtended"],
                    "name": org["name"],
                },
                "dischargeDate": discharge_date,
                "locale": "en-US",
                "country": "US",
                "metadata": self._prepare_captcha(
                    {
                        "marketConsentValue": False,
                        "refererUrl": "",
                        "verificationId": self.verification_id,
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
                **self._captcha_body_fields(),
            }

            if session_problem:
                step2_data, step2_status = self._start_fresh_verification(
                    "collectInactiveMilitaryPersonalInfo",
                    step2_body,
                    session_problem[1],
                    http_status=state_status,
                    error_ids=self._error_ids(state) if isinstance(state, dict) else None,
                )
            elif known_step in ("docUpload", "pending", "success"):
                step2_data, step2_status = state, state_status
            else:
                step2_data, step2_status = self._request("POST", target_url, step2_body)
                if step2_status != 200:
                    raise Exception(
                        f"Step 2 failed (status {step2_status}): {step2_data}"
                    )
            self._check_step_error(step2_data, "Step 2")

            logger.info("Step 2 completed: %s", step2_data.get("currentStep"))
            current_step = (
                step2_data.get("currentStep", current_step)
                if isinstance(step2_data, dict)
                else current_step
            )

            # Step 3: Skip SSO if needed
            if current_step in ["sso", "collectInactiveMilitaryPersonalInfo"]:
                logger.info("Step 3/4: Skipping SSO verification...")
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

            # Step 4: Upload document and complete
            logger.info("Step 4/4: Requesting upload URL and submitting document...")
            current_step = self._advance_to_document_upload(current_step)
            if current_step in ("pending", "success"):
                return self._submission_result({"currentStep": current_step})

            documents, submission_url = self._initiate_document_upload(
                [
                    self._document_descriptor(
                        "military_id.png", "image/png", img_data
                    )
                ]
            )
            logger.info("Upload URL obtained successfully")
            self._upload_documents(documents, [img_data])
            logger.info("Military ID uploaded successfully")

            step6_data = self._complete_document_upload(submission_url)
            logger.info(
                "Document submission completed: %s", step6_data.get("currentStep")
            )
            return self._submission_result(step6_data)

        except Exception as e:
            logger.error("Verification failed: %s", e)
            return self._verification_failure(e)


def main():
    """Command-line interface."""
    import sys

    print("=" * 60)
    print("SheerID Military Identity Verification Tool - ChatGPT Military")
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
