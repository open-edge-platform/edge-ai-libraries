import { ExternalLink } from "lucide-react";

const AGPL_3_0 = "AGPL-3.0";
const AGPL_3_0_URL =
  "https://www.ultralytics.com/legal/agpl-3-0-software-license";

type ModelLicenseProps = {
  license: string | null | undefined;
  iconPosition?: "left" | "right";
};

export const ModelLicense = ({
  license,
  iconPosition = "right",
}: ModelLicenseProps) => {
  if (!license) return <>-</>;
  if (license !== AGPL_3_0) return <>{license}</>;
  return (
    <a
      href={AGPL_3_0_URL}
      target="_blank"
      rel="noopener noreferrer"
      aria-label={`Open ${license} license text`}
      className="inline-flex items-center gap-1 text-primary underline-offset-4 hover:underline"
    >
      {iconPosition === "left" && <ExternalLink className="h-4 w-4" />}
      {license}
      {iconPosition === "right" && <ExternalLink className="h-4 w-4" />}
    </a>
  );
};
