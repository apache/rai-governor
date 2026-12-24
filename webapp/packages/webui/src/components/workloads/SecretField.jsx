// A password or token being typed: hidden, with a button to look at it.
import React, { useState } from 'react';
import { IconButton, InputAdornment, TextField } from '@mui/material';
import VisibilityIcon from '@mui/icons-material/Visibility';
import VisibilityOffIcon from '@mui/icons-material/VisibilityOff';

export default function SecretField({ label, value, onChange }) {
  const [show, setShow] = useState(false);
  return (
    <TextField
      size="small" fullWidth label={label} value={value} onChange={(e) => onChange(e.target.value)}
      type={show ? 'text' : 'password'} autoComplete="off" sx={{ bgcolor: '#fff' }}
      slotProps={{ input: { endAdornment: (
        <InputAdornment position="end">
          <IconButton size="small" aria-label={show ? 'Hide value' : 'Show value'} onClick={() => setShow(!show)}>
            {show ? <VisibilityOffIcon fontSize="small" /> : <VisibilityIcon fontSize="small" />}
          </IconButton>
        </InputAdornment>
      ) } }}
    />
  );
}
