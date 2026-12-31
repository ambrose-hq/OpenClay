import { useEffect, useState } from "react";
import api from "../lib/api";
import { when } from "../lib/format";
import { compare, portion } from "../lib/outreach";
import styles from "./Outreach.module.css";

const MOST = 50;
const COUNTS = [
  ["replied", "Replied"],
  ["bounced", "Bounced"],
  ["unsubscribed", "Unsubscribed"],
];

/** What came of each batch of approved emails, the newest first. */
export default function Results({ tableId, act }) {
  const [campaigns, setCampaigns] = useState(null);
  useEffect(() => {
    act(async () =>
      setCampaigns(await api(`/v1/tables/${tableId}/campaigns?limit=${MOST}`)),
    );
  }, []);
  if (!campaigns) return null;
  if (!campaigns.length)
    return (
      <p className={styles.empty}>
        Once you approve some emails, you see here who replied, who bounced and
        who unsubscribed.
      </p>
    );
  return (
    <>
      {campaigns.length === MOST && (
        <p className={styles.hint}>Showing the latest {MOST}.</p>
      )}
      {campaigns.map((c) => (
        <Campaign key={c.id} campaign={c} />
      ))}
    </>
  );
}

function Campaign({ campaign: c }) {
  const two = c.versions.length > 1;
  const visible = c.replies_visible && !c.test_mode;
  return (
    <article className={styles.campaign}>
      <h3>{c.versions[0].subject}</h3>
      <p className={styles.hint}>
        Approved {when(c.created_at)}
        {c.test_mode && ". Test mode was on, so nothing really went out"}
      </p>
      <div className={styles.scroll}>
        <table>
          <thead>
            <tr>
              <th scope="col">{two ? "Version" : "People"}</th>
              <th scope="col" className="num">
                Sent
              </th>
              {COUNTS.map(([key, label]) => (
                <th scope="col" key={key} className="num">
                  {label}
                </th>
              ))}
              <th scope="col" className="num">
                Waiting
              </th>
            </tr>
          </thead>
          <tbody>
            {c.versions.map((v, i) => (
              <tr key={i}>
                <th scope="row">
                  {two ? `${"AB"[i]}: ${v.subject}` : v.sent + v.waiting}
                </th>
                <td className="num">{v.sent}</td>
                {COUNTS.map(([key]) => (
                  <td key={key} className="num">
                    {/* Marked by hand, some are known without the mailbox. */}
                    {visible || v[key] || key === "unsubscribed" ? (
                      <>
                        <strong>{v[key]}</strong> {portion(v[key], v.sent)}
                      </>
                    ) : (
                      "Not known"
                    )}
                  </td>
                ))}
                <td className="num">{v.waiting}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {two && visible && <p>{compare(c.versions)}</p>}
      {!c.test_mode && (
        <p className={styles.hint}>
          {!c.replies_visible
            ? "To see replies and bounces, a workspace owner can add the incoming mail server under Mailboxes."
            : c.replies_checked_at && c.versions.some((v) => v.sent)
              ? `Replies up to ${when(c.replies_checked_at)}. We look every half hour. Automatic replies don’t count, and a “stop” counts as unsubscribed.`
              : "We look for replies every half hour, starting after the first email."}
        </p>
      )}
    </article>
  );
}
