import { redirect } from "next/navigation";

/**
 * The workspace root has one destination; sessions live under `/chat`.
 * `next.config.js` redirects `/` before routing, so this page is only a
 * fallback — it stays so links to `/` still resolve to a real page.
 */
export default function WorkspaceRootPage() {
  if (process.env.NEXT_PUBLIC_CN_COMMUNITY === "1") redirect("/learning/practice?dt_workspace=#community");
  redirect(process.env.NEXT_PUBLIC_CN_CHAT_HOME === "1" ? "/learning/practice" : process.env.NEXT_PUBLIC_CN_HOME === "1" ? "/learning/student" : "/chat");
}
