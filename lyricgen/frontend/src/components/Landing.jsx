import { useI18n } from "../i18n";
import ServiceStatusBanner from "./ServiceStatusBanner";
import LandingView from "./LandingView";

export default function Landing(props) {
  const { lang, setLang } = useI18n();
  return <LandingView {...props} lang={lang} setLang={setLang} banner={<ServiceStatusBanner variant="landing" />} />;
}
