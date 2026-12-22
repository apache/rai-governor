// /run/<id>/discuss, linked before Discuss became a tab of the run page.
import React from 'react';
import { Navigate, useParams } from 'react-router-dom';

export default function RunDiscussRedirect() {
  const { runId } = useParams();
  return <Navigate to={`/run/${encodeURIComponent(runId)}?tab=discuss`} replace />;
}
