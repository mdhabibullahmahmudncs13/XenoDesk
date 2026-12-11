import { AdminSubscriptionDetail } from "../../../../../components/admin/AdminBilling";

/** One subscription, in detail, with its state history. */
export default async function AdminSubscriptionDetailPage({
  params,
}: {
  params: Promise<{ subscription_id: string }>;
}) {
  const { subscription_id } = await params;
  return <AdminSubscriptionDetail subscriptionId={subscription_id} />;
}
