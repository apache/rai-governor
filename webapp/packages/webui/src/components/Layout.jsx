// webapp/packages/webui/src/components/Layout.jsx
import React, { useContext, useEffect, useState } from 'react';
import PropTypes from 'prop-types';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  AppBar,
  Toolbar,
  Typography,
  Box,
  CssBaseline,
  Button,
} from '@mui/material';
import ProfileMenu from './ProfileMenu';
import GovernorIcon from './GovernorIcon';
import FloatingChat from './FloatingChat';
import ViewAsBand from './ViewAsBand';
import memoryService from '../services/memoryService';
import { AuthContext } from '../contexts/AuthContextValue';

const Layout = ({ children }) => {
  const navigate = useNavigate();
  const location = useLocation();
  const auth = useContext(AuthContext);
  // Shown only where the API has memory on (MEMORY_ENABLED).
  const [memoryOn, setMemoryOn] = useState(false);

  useEffect(() => {
    let live = true;
    memoryService.isEnabled().then((on) => { if (live) setMemoryOn(on); });
    return () => { live = false; };
  }, []);

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', minHeight: '100vh' }}>
      <CssBaseline />
      <AppBar
        position="fixed"
        sx={{ 
          zIndex: (theme) => theme.zIndex.drawer + 1,
          bgcolor: '#18181b',
          borderBottom: '1px solid #27272a',
        }}
        elevation={0}
      >
        <Toolbar sx={{ minHeight: '56px !important' }}>
          <Box 
            sx={{ 
              display: 'flex', 
              alignItems: 'center', 
              gap: 1.5, 
              cursor: 'pointer',
              '&:hover': { opacity: 0.9 }
            }} 
            onClick={() => navigate('/')}
          >
            <GovernorIcon size={32} color="#ffffff" />
            <Typography 
              variant="h6" 
              noWrap 
              component="div" 
              sx={{ 
                fontWeight: 600, 
                letterSpacing: '-0.5px',
                color: '#fff'
              }}
            >
              Governor
            </Typography>
          </Box>
          <Button
            onClick={() => navigate('/projects')}
            sx={{
              ml: 3,
              color: '#fff',
              textTransform: 'none',
              bgcolor: location.pathname.startsWith('/projects') || location.pathname.startsWith('/run/') ? '#27272a' : 'transparent',
              '&:hover': { bgcolor: '#27272a' },
            }}
          >
            Workloads
          </Button>
          {memoryOn && (
            <Button
              onClick={() => navigate('/memories')}
              sx={{
                ml: 1,
                color: '#fff',
                textTransform: 'none',
                bgcolor: location.pathname.startsWith('/memories') ? '#27272a' : 'transparent',
                '&:hover': { bgcolor: '#27272a' },
              }}
            >
              Memory
            </Button>
          )}
          <Box sx={{ flexGrow: 1 }} />
          <ProfileMenu />
        </Toolbar>
      </AppBar>
      <Box
        component="main"
        sx={{
          flexGrow: 1,
          bgcolor: '#f8f9fa',
          pt: '56px', // Account for fixed AppBar
        }}
      >
        <ViewAsBand />
        {children}
      </Box>
      {/* Chat is for authors (POST /chat); undefined: an older API. */}
      {auth?.user?.canAuthor !== false && <FloatingChat />}
    </Box>
  );
};

Layout.propTypes = {
  children: PropTypes.node.isRequired,
};

export default Layout;