// webapp/packages/webui/src/pages/DeployedApisPage.jsx
import React, { useState, useEffect } from 'react';
import PropTypes from 'prop-types';
import { Link as RouterLink, useNavigate } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  Collapse,
  IconButton,
  Paper,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tooltip,
  Typography,
} from '@mui/material';
import ArrowBackIcon from '@mui/icons-material/ArrowBack';
import ExpandLessIcon from '@mui/icons-material/ExpandLess';
import ExpandMoreIcon from '@mui/icons-material/ExpandMore';
import VisibilityIcon from '@mui/icons-material/Visibility';
import agentService from '../services/agentService';
import workloadService from '../services/workloadService';

const COLUMNS = 4;

function Schema({ title, schema }) {
  return (
    <Box sx={{ flex: '1 1 320px', minWidth: 0 }}>
      <Typography variant="subtitle2" sx={{ mb: 1 }}>{title}</Typography>
      <Paper variant="outlined" sx={{ p: 1.5, bgcolor: '#fafafa' }}>
        <Box component="pre" sx={{ m: 0, fontSize: '0.8rem', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
          {JSON.stringify(schema, null, 2)}
        </Box>
      </Paper>
    </Box>
  );
}

Schema.propTypes = { title: PropTypes.string.isRequired, schema: PropTypes.object };

// One deployed agent, and under it, when open, what it takes and returns.
function ApiRow({ api, siteAdmin }) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const toggle = () => setOpen((o) => !o);
  const edge = open ? { borderBottom: 0 } : undefined;
  return (
    <>
      <TableRow hover sx={{ cursor: 'pointer' }} onClick={toggle}>
        <TableCell sx={edge}>
          <Typography variant="body2" sx={{ fontWeight: 500 }}>{api.friendlyName}</Typography>
        </TableCell>
        <TableCell sx={edge}>
          <Typography variant="body2" color="text.secondary" sx={{
            maxWidth: 300,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}>
            {api.description || 'No description'}
          </Typography>
        </TableCell>
        <TableCell sx={edge}>
          <Typography variant="body2" color="text.secondary" sx={{ fontFamily: 'monospace', fontSize: '0.8rem', wordBreak: 'break-all' }}>
            POST /rest/{api.friendlyName}
          </Typography>
        </TableCell>
        <TableCell align="right" sx={{ ...edge, whiteSpace: 'nowrap' }} onClick={(e) => e.stopPropagation()}>
          {/* Offer it to projects as a workload (B11). */}
          {siteAdmin && (
            <Button
              component={RouterLink} size="small"
              to={`/workload-catalog/new?deployment=${encodeURIComponent(api.friendlyName)}`}
              sx={{ textTransform: 'none', mr: 1 }}
            >
              Publish as workload
            </Button>
          )}
          <Tooltip title="View agent" arrow>
            <IconButton size="small" aria-label={`View ${api.friendlyName}`} onClick={() => navigate(`/agent/${api.agentId}`)}>
              <VisibilityIcon sx={{ fontSize: 18 }} />
            </IconButton>
          </Tooltip>
          <Tooltip title={open ? 'Hide schemas' : 'Show schemas'} arrow>
            <IconButton size="small" aria-label={`Schemas of ${api.friendlyName}`} aria-expanded={open} onClick={toggle}>
              {open ? <ExpandLessIcon sx={{ fontSize: 18 }} /> : <ExpandMoreIcon sx={{ fontSize: 18 }} />}
            </IconButton>
          </Tooltip>
        </TableCell>
      </TableRow>
      <TableRow>
        <TableCell colSpan={COLUMNS} sx={{ py: 0, ...(open ? undefined : { borderBottom: 0 }) }}>
          <Collapse in={open} timeout="auto" unmountOnExit>
            <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 2, pt: 1, pb: 2 }}>
              <Schema title="Input schema" schema={api.inputSchema} />
              <Schema title="Output schema" schema={api.outputSchema} />
            </Box>
          </Collapse>
        </TableCell>
      </TableRow>
    </>
  );
}

ApiRow.propTypes = {
  api: PropTypes.shape({
    friendlyName: PropTypes.string.isRequired,
    agentId: PropTypes.string,
    description: PropTypes.string,
    inputSchema: PropTypes.object,
    outputSchema: PropTypes.object,
  }).isRequired,
  siteAdmin: PropTypes.bool,
};

const DeployedApisPage = () => {
  const navigate = useNavigate();
  const [apis, setApis] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [siteAdmin, setSiteAdmin] = useState(false);

  useEffect(() => {
    // Publishing is for site admins; others don't get the button.
    workloadService.projects().then((out) => setSiteAdmin(Boolean(out.isSiteAdmin)), () => setSiteAdmin(false));
  }, []);

  useEffect(() => {
    const fetchApis = async () => {
      try {
        setLoading(true);
        setError(null);
        const deployedApis = await agentService.getDeployments();
        // The order the agent list uses.
        setApis([...deployedApis].sort((a, b) => (
          (a.friendlyName || '').localeCompare(b.friendlyName || '', undefined, { sensitivity: 'base' }))));
      } catch (err) {
        setError('Failed to load deployed APIs.');
        console.error(err);
      } finally {
        setLoading(false);
      }
    };

    fetchApis();
  }, []);

  return (
    <Box sx={{ p: 3, maxWidth: 1200, margin: '0 auto' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', mb: 3 }}>
        <IconButton size="small" aria-label="Back to the dashboard" onClick={() => navigate('/')} sx={{ mr: 1 }}>
          <ArrowBackIcon sx={{ fontSize: 20 }} />
        </IconButton>
        <Typography variant="h5" component="h1" sx={{ fontWeight: 600, flexGrow: 1 }}>
          Deployed APIs
        </Typography>
      </Box>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}

      {!error && (
        <Paper sx={{ overflow: 'hidden' }}>
          <TableContainer>
            {loading ? (
              <Box sx={{ display: 'flex', justifyContent: 'center', p: 4 }}>
                <CircularProgress size={28} />
              </Box>
            ) : apis.length === 0 ? (
              <Box sx={{ p: 4, textAlign: 'center' }}>
                <Typography color="text.secondary" variant="body2">
                  No agents are currently deployed as APIs.
                </Typography>
              </Box>
            ) : (
              <Table>
                <TableHead>
                  <TableRow sx={{ bgcolor: '#fafafa' }}>
                    <TableCell>Name</TableCell>
                    <TableCell>Description</TableCell>
                    <TableCell>Endpoint</TableCell>
                    <TableCell align="right">Actions</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {apis.map((api) => <ApiRow key={api.friendlyName} api={api} siteAdmin={siteAdmin} />)}
                </TableBody>
              </Table>
            )}
          </TableContainer>
        </Paper>
      )}
    </Box>
  );
};

export default DeployedApisPage;
