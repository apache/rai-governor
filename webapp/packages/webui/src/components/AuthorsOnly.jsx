import { useContext } from 'react';
import PropTypes from 'prop-types';
import { Navigate } from 'react-router-dom';
import { AuthContext } from '../contexts/AuthContextValue';

// Pages for those who may write agents. Anyone else (canAuthor false) goes
// to Workloads; undefined (an older API) shows the page, as before.
const AuthorsOnly = ({ children }) => {
  const auth = useContext(AuthContext);
  if (auth?.user?.canAuthor === false) return <Navigate to="/projects" replace />;
  return children;
};

AuthorsOnly.propTypes = {
  children: PropTypes.node.isRequired,
};

export default AuthorsOnly;
