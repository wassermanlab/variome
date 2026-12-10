
import { ThemeProvider } from '@mui/material/styles';
import CssBaseline from '@mui/material/CssBaseline';
import { BrowserRouter, Routes, Route, useLocation } from 'react-router-dom';
import { useEffect, useState, Component, captureOwnerStack } from 'react';
import _ from 'lodash';
import { Container, Box } from '@mui/material';

import theme from './styles/theme.jsx';
import Api from './Api.jsx';
import Profile from './pages/profile.jsx'
import Logout from './pages/logout.jsx'
import Home from './pages/home.jsx';
import Variant from './pages/variant.jsx';
import SVSearch from './pages/sv-search.jsx';

import AppLayoutWithNavigation from './AppLayoutWithNavigation.jsx';
import { Content } from './ContentParsing.jsx';


class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(error) {
    // Update state so the next render will show the fallback UI.
    return { hasError: true };
  }

  componentDidCatch(error, info) {
    console.error(
      error,
      // Example "componentStack":
      //   in ComponentThatThrows (created by App)
      //   in ErrorBoundary (created by App)
      //   in div (created by App)
      //   in App
      info.componentStack,
      // Warning: `captureOwnerStack` is not available in production.
      captureOwnerStack(),
    );
  }

  render() {
    if (this.state.hasError) {
      // You can render any custom fallback UI
      return this.props.fallback;
    }

    return this.props.children;
  }
}

function AppRouter() {
  //  const [user, setUser] = useState({email:"asdf@example.com"});
  const [user, setUser] = useState(null);
  const [settingsFetched, setSettingsFetched] = useState(false);
  const [pageTitle, setPageTitle] = useState(import.meta.env.BVL_TITLE);
  const [homePageMessage, setHomePageMessage] = useState(null);

  const [exampleSnv, setExampleSnv] = useState(null);
  const [exampleMt, setExampleMt] = useState(null);
  const [exampleSv, setExampleSv] = useState(null);



  useEffect(() => {
    if (!settingsFetched) {

      Api.get('settings').then((data) => {
        console.log(data);
        setExampleSnv(_.get(data, 'settings.example_snv'));
        setExampleMt(_.get(data, 'settings.example_mt'));
        //              setPageTitle(_.get(data,'settings.site_title'));
        setHomePageMessage(_.get(data, 'settings.home_page_message'));
        setSettingsFetched(true);
      });
    }

  }, [_.isEmpty(exampleSnv) && _.isEmpty(pageTitle)]);

  function VerifyAuth() {
    Api.get('user', { json: true }).then((response) => {
      var newUser = _.get(response, 'user');
      if (_.isObject(newUser) && _.has(newUser, 'email') && newUser.email) {
        setUser(existingUser => {
          if (_.isEmpty(existingUser)) {
            return newUser;
          } else {
            return existingUser;
          }
        });

      } else if (_.isObject(newUser) && !_.has(newUser, 'email')) {
        console.log("found a logged in user, except there is no email address. Please set it to enable authenticating")
      } else {

        setUser(existingUser => {
          if (_.isObject(existingUser)) {
            return null;
          } else {
            return existingUser; // which is null, but won't cause repaint
          }
        });
      }
    }).catch((error) => {
      console.error("error verifying auth", error);
      setUser(null);
    });
  }

  var throttledVerify = _.throttle(VerifyAuth, 1000, {leading: true, trailing:false});

  useEffect(() => {
    window.addEventListener("browserReactivated", throttledVerify);
    throttledVerify();
    //VerifyAuth()
    return () => {
      window.removeEventListener("browserReactivated", throttledVerify); 
    }
  }, []);

  function ScrollToTop() {
    const { pathname } = useLocation();
    useEffect(() => {
      window.scrollTo(0, 0);
    }, [pathname]);

    return null;
  }

  function PageWithContent(content) {


    return (
      <Container maxWidth="xl">
        <Box>
          {content}
        </Box>
      </Container>
    );
  }

  return (
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <BrowserRouter>
        <ScrollToTop />
        <Routes>
          <Route path="/*" element={
            <AppLayoutWithNavigation user={user} pageTitle={pageTitle}>
              <ErrorBoundary fallback={<p>Something went wrong</p>}>
                <Routes>
                  <Route path="/" exact element={<Home user={user} pageTitle={pageTitle} setPageTitle={setPageTitle} examples={{ snv: exampleSnv, mt: exampleMt }} message={homePageMessage} />} />
                  {user && <Route path="/sv-search" element={<SVSearch />} />}
                  {
                    Content.map(({ name, urlPath, content }) => {
                      return (
                        <Route key={urlPath} path={`/${urlPath}`} element={PageWithContent(content)} />
                      );
                    })
                  }
                  {user && <Route path="/variant/:varId" loader={({ params }) => { }} action={({ params }) => { }} element={<Variant pageTitle={pageTitle} />} />}
                  {user && <Route path="/profile" element={<Profile user={user} />} />}
                  {user && <Route path="/logout" element={<Logout user={user} setUser={setUser} />} />}
                </Routes>
              </ErrorBoundary>
            </AppLayoutWithNavigation>
          } />
        </Routes>
      </BrowserRouter>
    </ThemeProvider>
  )
}

export default AppRouter;